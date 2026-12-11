"""Customer payment check. This module never sends coin."""
import hmac
import hashlib
import json
import threading
import time
from decimal import Decimal, ROUND_DOWN
from pathlib import Path

from eth_account import Account
from eth_account.messages import encode_defunct

WEI = Decimal(10) ** 18


def price_wei(lcai):
    return int((Decimal(str(lcai)) * WEI).to_integral_value(rounding=ROUND_DOWN))


def rows_covered(value_wei, one_row_wei):
    if one_row_wei <= 0:
        raise ValueError("price is not set")
    return int(value_wei) // int(one_row_wei)


def pay_message(wallet, tx_hash):
    return "LightReceipt\nwallet:%s\ntx:%s" % (wallet.lower(), tx_hash.lower())


def owner_message(wallet, rows, nonce):
    return "LightReceipt\nwallet:%s\nrows:%d\nnonce:%s" % (wallet.lower(), int(rows), nonce)


def recover(message, signature):
    return Account.recover_message(encode_defunct(text=message), signature=signature).lower()


def issue_token(secret, wallet, tx_hash, ttl=900, now=None):
    if not secret:
        return None
    exp = int(now if now is not None else time.time()) + int(ttl)
    body = "%s|%s|%d" % (wallet.lower(), tx_hash.lower(), exp)
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    return body + "|" + sig


def token_ok(secret, token, wallet, tx_hash, now=None):
    if not secret or not token:
        return False
    parts = token.split("|")
    if len(parts) != 4:
        return False
    w, tx, exp, sig = parts
    body = "%s|%s|%s" % (w, tx, exp)
    expect = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expect, sig):
        return False
    if w != wallet.lower() or tx != tx_hash.lower():
        return False
    current = int(now if now is not None else time.time())
    return current <= int(exp)


class CreditStore:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()

    def _read(self):
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text() or "{}")

    def _write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data))

    def get(self, tx_hash):
        with self.lock:
            row = self._read().get(tx_hash.lower())
            return None if row is None else dict(row)

    def open_credit(self, tx_hash, wallet, count):
        key = tx_hash.lower()
        with self.lock:
            data = self._read()
            if key in data:
                raise ValueError("payment already used")
            data[key] = {"wallet": wallet.lower(), "remaining": int(count), "total": int(count)}
            self._write(data)

    def take(self, tx_hash, wallet):
        key = tx_hash.lower()
        with self.lock:
            data = self._read()
            row = data.get(key)
            if not row or row["wallet"] != wallet.lower() or int(row["remaining"]) < 1:
                return False
            row["remaining"] = int(row["remaining"]) - 1
            data[key] = row
            self._write(data)
            return True

    def give_back(self, tx_hash, wallet):
        key = tx_hash.lower()
        with self.lock:
            data = self._read()
            row = data.get(key)
            if not row or row["wallet"] != wallet.lower():
                return False
            row["remaining"] = int(row["remaining"]) + 1
            data[key] = row
            self._write(data)
            return True


def check_native_payment(tx, receipt, payer, receive, one_row_wei):
    if (tx.get("from") or "").lower() != payer.lower():
        raise ValueError("payment was not sent from the signed wallet")
    if (tx.get("to") or "").lower() != receive.lower():
        raise ValueError("payment was not sent to the receive address")
    if int(receipt.get("status")) != 1:
        raise ValueError("payment transaction failed")
    count = rows_covered(int(tx.get("value") or 0), one_row_wei)
    if count < 1:
        raise ValueError("payment does not cover one row")
    return count


def _as_int(value):
    if isinstance(value, int):
        return value
    text = str(value or "0").strip()
    if text.startswith(("0x", "0X")):
        return int(text, 16)
    return int(text)


def payment_fields(tx, receipt, chain_id):
    """Normalize an RPC tx. Reject any chain other than Lightchain mainnet."""
    if _as_int(chain_id) != 9200:
        raise ValueError("chain is not 9200")
    if not tx or not receipt:
        raise ValueError("payment transaction was not found")
    return (
        {"from": tx.get("from"), "to": tx.get("to"), "value": _as_int(tx.get("value") or 0)},
        {"status": _as_int(receipt.get("status") or 0)},
    )


def read_chain_payment(rpc_url, tx_hash):
    """Read one payment tx from chain 9200. Tests never call this."""
    import urllib.request
    def rpc(method, params):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        req = urllib.request.Request(rpc_url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode())
        if payload.get("error"):
            raise ValueError("chain read failed")
        return payload.get("result")
    return payment_fields(
        rpc("eth_getTransactionByHash", [tx_hash]),
        rpc("eth_getTransactionReceipt", [tx_hash]),
        rpc("eth_chainId", []),
    )
