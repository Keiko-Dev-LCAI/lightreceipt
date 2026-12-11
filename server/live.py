"""Live job helpers. One draw, any worker. Tests inject fakes and do not open a socket."""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from eth_account import Account
from eth_account.messages import encode_defunct
from eth_hash.auto import keccak

from . import aivm
from .receipt import CHAIN_ID, JOB_REGISTRY

BEACON = "https://beacon.mainnet.lightchain.ai"
GAS_LIMIT = 120_000
GAS_CAP_WEI = 1_000_000_000_000_000  # 0.001 LCAI
JOB_COMPLETED = "0xdb545db74bae046337ed01971cf61569fd1a1460ff8ed511ab19ceaac1326377"
BLOB_BYTES = 131072
WAIT_TRIES = 55
WAIT_PAUSE_S = 6
COMPLETE_DEADLINE_S = 120


def selector(signature):
    return keccak(signature.encode())[:4]


def pad_address(addr):
    raw = str(addr).lower().replace("0x", "")
    if len(raw) != 40:
        raise ValueError("address")
    return bytes.fromhex(raw.rjust(64, "0"))


def blob_ciphertext(blob):
    """EIP-4844 blob: 32-byte field elements with a zero top byte, then a uint32 length."""
    if len(blob) != BLOB_BYTES:
        raise ValueError("blob length")
    packed = bytearray()
    for i in range(0, len(blob), 32):
        if blob[i] != 0:
            raise ValueError("blob field element is not a data element")
        packed.extend(blob[i + 1:i + 32])
    length = int.from_bytes(packed[:4], "big")
    if length < 28 or 4 + length > len(packed):
        raise ValueError("blob ciphertext length is out of range")
    return bytes(packed[4:4 + length])


def parse_job_completed(log_entry):
    data_hex = str(log_entry.get("data") or "")
    if data_hex[:2].lower() == "0x":
        data_hex = data_hex[2:]
    data = bytes.fromhex(data_hex)
    if len(data) < 64:
        raise ValueError("JobCompleted data is short")
    topics = log_entry.get("topics") or []
    worker_topic = str(topics[2])
    block = log_entry.get("blockNumber")
    if isinstance(block, str):
        block_no = int(block, 16) if block[:2].lower() == "0x" else int(block)
    else:
        block_no = int(block or 0)
    return {
        "responseHash": "0x" + data[:32].hex(),
        "ciphertextHash": "0x" + data[32:64].hex(),
        "worker": "0x" + worker_topic[-40:].lower(),
        "completeTx": log_entry.get("transactionHash"),
        "blockNumber": block_no,
    }


def ciphertext_from_completion(parsed, get_block, beacon_get):
    """Look back up to 48 blocks for the blob tx, then read that beacon blob."""
    response_hash = parsed["responseHash"]
    completion = int(parsed["blockNumber"])
    blob_block = None
    stop = max(0, completion - 48) - 1
    for n in range(completion, stop, -1):
        block = get_block(n) or {}
        found = False
        for tx in block.get("transactions") or []:
            hashes = [str(h).lower() for h in (tx.get("blobVersionedHashes") or [])]
            if response_hash.lower() in hashes:
                blob_block = block
                found = True
                break
        if found:
            break
    if not blob_block:
        raise RuntimeError("response blob tx not found near completion block")
    parent = str(blob_block.get("parentBeaconBlockRoot") or "")
    if not parent.startswith("0x") and not parent.startswith("0X"):
        parent = "0x" + parent
    headers = beacon_get("/eth/v1/beacon/headers", {"parent_root": parent})
    rows = headers.get("data") or []
    if not rows:
        raise RuntimeError("beacon has not published the blob slot yet")
    slot = rows[0]["header"]["message"]["slot"]
    blobs = beacon_get("/eth/v1/beacon/blobs/%s" % slot, {"versioned_hashes": response_hash})
    encoded = (blobs.get("data") or [None])[0]
    if not encoded:
        raise RuntimeError("beacon blob list was empty")
    raw = str(encoded)
    if raw[:2].lower() == "0x":
        raw = raw[2:]
    cipher = blob_ciphertext(bytes.fromhex(raw))
    digest = "0x" + keccak(cipher).hex()
    if digest.lower() != str(parsed["ciphertextHash"]).lower():
        raise RuntimeError("blob ciphertext does not match JobCompleted")
    return cipher


def wait_for_completion(get_logs, attempts, pause):
    """Poll a fixed number of times. pause is skipped when the first read has logs."""
    for i in range(int(attempts)):
        logs = get_logs() or []
        if logs:
            return logs
        if i + 1 < int(attempts):
            pause()
    return []


def require_delegate(balance, cap=None):
    """Stop when the delegate is missing or the prepaid balance is under one job. No deposit."""
    cap = aivm.CAP_WEI if cap is None else int(cap)
    if balance.get("delegateAuthorized") is not True:
        raise RuntimeError("delegate is not authorized")
    delegate = balance.get("delegate")
    if not delegate:
        raise RuntimeError("delegate address is missing")
    prepaid = int(balance.get("balance") or 0)
    if prepaid < cap:
        raise RuntimeError("prepaid balance is below the job cap")
    return delegate


def set_allowance(chain, delegate, cap=None):
    """Set the one-job cap. Send nothing when the allowance is already that cap."""
    cap = aivm.CAP_WEI if cap is None else int(cap)
    current = int(chain.allowance(delegate))
    if current == cap:
        return None
    gas_price = int(chain.gas_price())
    if GAS_LIMIT * gas_price > GAS_CAP_WEI:
        raise RuntimeError("gas too high for allowance tx")
    data = selector("setDelegateAllowance(address,uint256)") + pad_address(delegate) + int(cap).to_bytes(32, "big")
    return chain.send(data, GAS_LIMIT, gas_price)


def claim_timeout_data(job_id):
    return selector("claimTimeout(uint256)") + int(job_id).to_bytes(32, "big")


def claim_timeout_sender(chain):
    """Server-wallet claimTimeout. The receive wallet is not the sender."""

    def sender(job_id):
        gas_price = int(chain.gas_price())
        if GAS_LIMIT * gas_price > GAS_CAP_WEI:
            raise RuntimeError("gas too high for claimTimeout")
        return chain.send(claim_timeout_data(job_id), GAS_LIMIT, gas_price)

    return sender


class GatewaySession:
    """http(method, path, body, headers) -> (status, obj). No socket of its own."""

    def __init__(self, address, sign_message, http):
        self.address = address
        self.sign_message = sign_message
        self.http = http
        self.token = ""

    def authorize(self):
        status, challenge = self.http("GET", "/api/auth/challenge?address=" + self.address, None, {})
        if status != 200 or not (challenge or {}).get("message"):
            raise RuntimeError("gateway challenge failed")
        message = challenge["message"]
        signature = self.sign_message(message)
        status, verified = self.http(
            "POST", "/api/auth/verify", {"message": message, "signature": signature}, {},
        )
        token = (verified or {}).get("token")
        if status != 200 or not token:
            raise RuntimeError("gateway verify failed")
        self.token = token
        return self.token

    def _headers(self):
        if not self.token:
            self.authorize()
        return {"Authorization": "Bearer " + self.token}

    def post(self, path, body):
        status, obj = self.http("POST", path, body, self._headers())
        if status < 200 or status >= 300:
            raise RuntimeError("gateway call failed")
        return obj or {}

    def get_json(self, path):
        status, obj = self.http("GET", path, None, self._headers())
        if status != 200:
            raise RuntimeError("gateway call failed")
        return obj or {}

    def get_model_id(self):
        listed = self.get_json("/api/models")
        for model in listed.get("models") or []:
            if model.get("name") == aivm.MODEL_NAME:
                return model["id"]
        raise RuntimeError("model is not listed")


class RpcChain:
    """rpc(method, params) is injected. send signs locally and returns the rpc result."""

    def __init__(self, rpc, private_key, me):
        self.rpc = rpc
        self.account = Account.from_key(private_key)
        self.me = me

    def allowance(self, delegate):
        data = selector("delegateAllowance(address,address)") + pad_address(self.me) + pad_address(delegate)
        raw = self.rpc("eth_call", [{"to": JOB_REGISTRY, "data": "0x" + data.hex()}, "latest"])
        if not raw or raw == "0x":
            return 0
        return int(raw, 16)

    def gas_price(self):
        raw = self.rpc("eth_gasPrice", [])
        price = int(raw, 16) if isinstance(raw, str) else int(raw or 0)
        if price <= 0:
            price = 1_000_000_000
        bumped = (price * 135) // 100
        if bumped < price + 1:
            bumped = price + 1
        return bumped

    def send(self, data, gas, gas_price):
        if int(gas) * int(gas_price) > GAS_CAP_WEI:
            raise RuntimeError("gas too high")
        nonce_raw = self.rpc("eth_getTransactionCount", [self.account.address, "latest"])
        nonce = int(nonce_raw, 16) if isinstance(nonce_raw, str) else int(nonce_raw)
        payload = data if isinstance(data, (bytes, bytearray)) else bytes.fromhex(str(data).replace("0x", ""))
        tx = {
            "nonce": nonce,
            "gasPrice": int(gas_price),
            "gas": int(gas),
            "to": JOB_REGISTRY,
            "value": 0,
            "data": bytes(payload),
            "chainId": CHAIN_ID,
        }
        signed = self.account.sign_transaction(tx)
        raw = getattr(signed, "raw_transaction", None)
        if raw is None:
            raw = signed.rawTransaction
        return self.rpc("eth_sendRawTransaction", ["0x" + bytes(raw).hex()])


def _http_json(method, url, body, headers, timeout=30):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method)
    for name, value in (headers or {}).items():
        req.add_header(name, value)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw.decode()) if raw else {})
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read()
        finally:
            exc.close()
        try:
            parsed = json.loads(raw.decode()) if raw else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            parsed = {}
        return exc.code, parsed


def _fee_wei(rpc, job_id):
    data = selector("getJob(uint256)") + int(job_id).to_bytes(32, "big")
    raw = rpc("eth_call", [{"to": JOB_REGISTRY, "data": "0x" + data.hex()}, "latest"])
    if not raw or raw == "0x":
        return 0
    blob = bytes.fromhex(str(raw)[2:])
    if len(blob) < 128:
        return 0
    return int.from_bytes(blob[96:128], "big")


def run_live(private_key, prompt):
    """Talks to the public gateway. The test suite does not call this."""
    account = Account.from_key(private_key)
    rpc_url = os.environ.get("LCAI_RPC", "https://rpc.mainnet.lightchain.ai").strip() or "https://rpc.mainnet.lightchain.ai"

    def http(method, path, body, headers):
        url = path if path.startswith("http") else aivm.GATEWAY + path
        return _http_json(method, url, body, headers)

    def sign_message(message):
        signed = account.sign_message(encode_defunct(text=message))
        return "0x" + signed.signature.hex()

    def rpc(method, params):
        _status, obj = _http_json("POST", rpc_url, {
            "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
        }, {})
        if not isinstance(obj, dict) or obj.get("error"):
            raise RuntimeError("rpc failed")
        return obj.get("result")

    session = GatewaySession(account.address, sign_message, http)
    balance = session.get_json("/api/balance")
    delegate = require_delegate(balance)
    chain = RpcChain(rpc, private_key, account.address)
    model_id = session.get_model_id()

    def beacon_get(path, params):
        query = urllib.parse.urlencode(params)
        _status, obj = _http_json(
            "GET", BEACON + path + "?" + query, None, {"User-Agent": "Mozilla/5.0"},
        )
        return obj or {}

    def fetch_completed(job_id):
        topic_job = "0x" + int(job_id).to_bytes(32, "big").hex()
        start_hex = rpc("eth_blockNumber", []) or "0x0"
        started = time.time()

        def get_logs():
            found = rpc("eth_getLogs", [{
                "fromBlock": start_hex,
                "toBlock": "latest",
                "address": JOB_REGISTRY,
                "topics": [JOB_COMPLETED, topic_job],
            }])
            return found or []

        logs = wait_for_completion(get_logs, WAIT_TRIES, lambda: time.sleep(WAIT_PAUSE_S))
        if not logs:
            aivm.claim_if_due(
                time.time(), started + COMPLETE_DEADLINE_S, job_id, claim_timeout_sender(chain),
            )
            raise RuntimeError("job did not complete")
        parsed = parse_job_completed(logs[-1])

        def get_block(n):
            return rpc("eth_getBlockByNumber", [hex(n), True]) or {}

        cipher = ciphertext_from_completion(parsed, get_block, beacon_get)
        return {
            "worker": parsed["worker"],
            "completeTx": parsed["completeTx"],
            "ciphertext": cipher,
            "ciphertextHash": parsed["ciphertextHash"],
            "responseHash": parsed["responseHash"],
            "feeWei": _fee_wei(rpc, job_id),
            "status": "completed",
        }

    return aivm.OneDraw().run_job(
        session.post,
        lambda amount: set_allowance(chain, delegate, amount),
        fetch_completed,
        model_id,
        prompt,
    )


def build_runner(live_jobs, private_key):
    """None unless live jobs are switched on and a key is present. Calling it hits the network."""
    key = (private_key or "").strip()
    if not live_jobs or not key:
        return None

    def runner(prompt):
        return run_live(key, prompt)

    return runner
