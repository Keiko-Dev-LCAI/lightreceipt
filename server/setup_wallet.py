"""One-time JobRegistry funding. Tests inject fakes and do not open a socket."""
import os
import time
from decimal import Decimal, InvalidOperation

from eth_account import Account
from eth_account.messages import encode_defunct

from . import aivm
from .live import GAS_CAP_WEI, GatewaySession, _http_json, pad_address, selector
from .receipt import CHAIN_ID, JOB_REGISTRY

DEPOSIT_GAS = 250_000
ALLOWANCE_GAS = 120_000
MIN_NATIVE_WEI = 500_000_000_000_000_000
READS = 8
PAUSE_S = 2


def lcai_to_wei(text):
    raw = str(text if text is not None else "").strip()
    if not raw:
        raise RuntimeError("SETUP_DEPOSIT_LCAI is not set")
    try:
        amount = Decimal(raw)
    except InvalidOperation as exc:
        raise RuntimeError("SETUP_DEPOSIT_LCAI is not a number") from exc
    if amount <= 0:
        raise RuntimeError("SETUP_DEPOSIT_LCAI must be positive")
    wei = amount * Decimal(10 ** 18)
    if wei != wei.to_integral_value():
        raise RuntimeError("SETUP_DEPOSIT_LCAI is not a whole wei amount")
    return int(wei)


def _address_ok(addr):
    text = str(addr or "")
    if len(text) != 42 or not text.startswith("0x"):
        return False
    try:
        int(text[2:], 16)
    except ValueError:
        return False
    return True


def fund(get_balance, chain, deposit_wei, pause):
    """Fund prepaid balance, then set the one-job cap. No second deposit."""
    balance = get_balance() or {}
    delegate = str(balance.get("delegate") or "")
    if not _address_ok(delegate):
        raise RuntimeError("delegate is missing")
    price = int(chain.gas_price())
    if int(DEPOSIT_GAS) * price > GAS_CAP_WEI or int(ALLOWANCE_GAS) * price > GAS_CAP_WEI:
        raise RuntimeError("gas too high")
    native = int(chain.native_wei())
    if native - int(deposit_wei) < MIN_NATIVE_WEI:
        raise RuntimeError("deposit would leave under 0.5 LCAI for gas")
    if balance.get("delegateAuthorized") is True:
        deposit_data = selector("deposit()")
    else:
        deposit_data = selector("depositAndAuthorize(address)") + pad_address(delegate)
    deposit_tx = chain.send(deposit_data, DEPOSIT_GAS, price, int(deposit_wei))
    allow_data = (
        selector("setDelegateAllowance(address,uint256)")
        + pad_address(delegate)
        + int(aivm.CAP_WEI).to_bytes(32, "big")
    )
    allow_tx = chain.send(allow_data, ALLOWANCE_GAS, price, 0)
    last = balance
    allowance = 0
    for i in range(READS):
        last = get_balance() or {}
        allowance = int(chain.allowance(delegate))
        prepaid = int(last.get("balance") or 0)
        ready = (
            last.get("delegateAuthorized") is True
            and prepaid >= int(deposit_wei)
            and allowance == aivm.CAP_WEI
        )
        if ready or i + 1 == READS:
            break
        pause()
    return {
        "prepaid": int(last.get("balance") or 0),
        "delegateAuthorized": last.get("delegateAuthorized") is True,
        "allowance": allowance,
        "txs": [deposit_tx, allow_tx],
    }


def format_report(result):
    lines = [
        "prepaid %s" % result["prepaid"],
        "delegateAuthorized %s" % ("true" if result["delegateAuthorized"] else "false"),
        "allowance %s" % result["allowance"],
    ]
    for tx in result["txs"]:
        lines.append("tx %s" % tx)
    return "\n".join(lines) + "\n"


class ValueChain:
    """Signs a registry call that can carry native value. rpc is injected."""

    def __init__(self, rpc, private_key):
        self.rpc = rpc
        self.account = Account.from_key(private_key)
        self._nonce = None

    def native_wei(self):
        raw = self.rpc("eth_getBalance", [self.account.address, "latest"])
        return int(raw, 16) if isinstance(raw, str) else int(raw or 0)

    def gas_price(self):
        raw = self.rpc("eth_gasPrice", [])
        price = int(raw, 16) if isinstance(raw, str) else int(raw or 0)
        if price <= 0:
            price = 1_000_000_000
        bumped = (price * 135) // 100
        if bumped < price + 1:
            bumped = price + 1
        return bumped

    def allowance(self, delegate):
        data = selector("delegateAllowance(address,address)") + pad_address(self.account.address) + pad_address(delegate)
        raw = self.rpc("eth_call", [{"to": JOB_REGISTRY, "data": "0x" + data.hex()}, "latest"])
        if not raw or raw == "0x":
            return 0
        return int(raw, 16)

    def send(self, data, gas, gas_price, value):
        if int(gas) * int(gas_price) > GAS_CAP_WEI:
            raise RuntimeError("gas too high")
        if self._nonce is None:
            raw = self.rpc("eth_getTransactionCount", [self.account.address, "pending"])
            self._nonce = int(raw, 16) if isinstance(raw, str) else int(raw)
        nonce = self._nonce
        self._nonce += 1
        payload = data if isinstance(data, (bytes, bytearray)) else bytes.fromhex(str(data).replace("0x", ""))
        tx = {
            "nonce": nonce,
            "gasPrice": int(gas_price),
            "gas": int(gas),
            "to": JOB_REGISTRY,
            "value": int(value),
            "data": bytes(payload),
            "chainId": CHAIN_ID,
        }
        signed = self.account.sign_transaction(tx)
        raw_tx = getattr(signed, "raw_transaction", None)
        if raw_tx is None:
            raw_tx = signed.rawTransaction
        return self.rpc("eth_sendRawTransaction", ["0x" + bytes(raw_tx).hex()])


def _rpc(rpc_url):
    def rpc(method, params):
        _status, obj = _http_json("POST", rpc_url, {
            "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
        }, {"User-Agent": "lightreceipt-check"})
        if not isinstance(obj, dict) or obj.get("error"):
            raise RuntimeError("rpc failed")
        return obj.get("result")

    return rpc


def main():
    key = os.environ.get("LIGHTCHAIN_PRIVATE_KEY", "").strip()
    if not key:
        raise SystemExit("LIGHTCHAIN_PRIVATE_KEY is not set")
    deposit_wei = lcai_to_wei(os.environ.get("SETUP_DEPOSIT_LCAI", ""))
    account = Account.from_key(key)
    rpc_url = os.environ.get("LCAI_RPC", "https://rpc.mainnet.lightchain.ai").strip()
    rpc_url = rpc_url or "https://rpc.mainnet.lightchain.ai"

    def http(method, path, body, headers):
        url = path if str(path).startswith("http") else aivm.GATEWAY + path
        return _http_json(method, url, body, headers)

    def sign_message(message):
        signed = account.sign_message(encode_defunct(text=message))
        sig = signed.signature.hex()
        return sig if sig.startswith("0x") else "0x" + sig

    session = GatewaySession(account.address, sign_message, http)
    chain = ValueChain(_rpc(rpc_url), key)
    result = fund(
        lambda: session.get_json("/api/balance"),
        chain,
        deposit_wei,
        lambda: time.sleep(PAUSE_S),
    )
    del key, account
    print(format_report(result), end="")
    ready = (
        result["delegateAuthorized"]
        and result["prepaid"] >= deposit_wei
        and result["allowance"] == aivm.CAP_WEI
    )
    if not ready:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
