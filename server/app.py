"""LightReceipt HTTP server. Logs the path only. Never logs a prompt, answer, or session key."""
import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import aivm, receipt
from .pay import (
    CreditStore, check_native_payment, issue_token, owner_message, pay_message,
    price_wei, recover, token_ok,
)

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "static"


def settings_from_env():
    price = os.environ.get("ROW_PRICE_LCAI", "0.025").strip() or "0.025"
    return {
        "receive": os.environ.get("KEIKO_RECEIVE_WALLET", "").strip().lower(),
        "owners": {w.strip().lower() for w in os.environ.get("OWNER_WALLET", "").split(",") if w.strip()},
        "price_lcai": str(Decimal(price)),
        "price_wei": price_wei(price),
        "chain_fee": os.environ.get("LCAI_PER_JOB", "0.02").strip() or "0.02",
        "token_secret": os.environ.get("PAYMENT_TOKEN_SECRET", ""),
        "rpc": os.environ.get("KEIKO_RPC_URL", "https://rpc.mainnet.lightchain.ai").strip(),
        "store_path": os.environ.get("USED_TX_FILE", "/tmp/lightreceipt-used-tx.json"),
        "live_jobs": os.environ.get("LIGHTRECEIPT_LIVE_JOBS", "") == "1",
    }


class Service:
    def __init__(self, settings, store, fetch_tx=None, runner=None):
        self.settings = settings
        self.store = store
        self.fetch_tx = fetch_tx
        self.runner = runner

    def payments_on(self):
        return bool(self.settings["receive"])

    def config(self):
        return {
            "model": aivm.MODEL_NAME,
            "secondModel": "off",
            "priceLcai": self.settings["price_lcai"],
            "chainFeeLcai": self.settings["chain_fee"],
            "paymentsOn": self.payments_on(),
            "receive": self.settings["receive"],
            "jobCapLcai": "0.049",
        }

    def open_payment(self, body):
        if not self.payments_on():
            raise PermissionError("payment check is not on")
        wallet = (body.get("wallet") or "").strip().lower()
        signature = body.get("signature") or ""
        if not wallet or not signature:
            raise ValueError("wallet and signature are required")
        if wallet in self.settings["owners"] and body.get("nonce"):
            rows = int(body.get("rows") or 1)
            if rows < 1:
                raise ValueError("rows")
            message = owner_message(wallet, rows, body["nonce"])
            if recover(message, signature) != wallet:
                raise ValueError("signature does not match the wallet")
            tx_hash = "owner:" + str(body["nonce"])
            self.store.open_credit(tx_hash, wallet, rows)
            token = issue_token(self.settings["token_secret"], wallet, tx_hash)
            return {"tx": tx_hash, "rows": rows, "token": token}
        tx_hash = (body.get("tx") or "").strip().lower()
        if not tx_hash:
            raise ValueError("tx is required")
        if recover(pay_message(wallet, tx_hash), signature) != wallet:
            raise ValueError("signature does not match the wallet")
        if self.fetch_tx is None:
            raise RuntimeError("chain reader is not configured")
        tx, receipt_tx = self.fetch_tx(tx_hash)
        count = check_native_payment(tx, receipt_tx, wallet, self.settings["receive"], self.settings["price_wei"])
        self.store.open_credit(tx_hash, wallet, count)
        token = issue_token(self.settings["token_secret"], wallet, tx_hash)
        return {"tx": tx_hash, "rows": count, "token": token}

    def _authorized(self, body):
        wallet = (body.get("wallet") or "").strip().lower()
        tx_hash = (body.get("tx") or "").strip().lower()
        signature = body.get("signature") or ""
        token = body.get("token") or ""
        if not wallet or not tx_hash:
            raise ValueError("wallet and tx are required")
        if token and token_ok(self.settings["token_secret"], token, wallet, tx_hash):
            return wallet, tx_hash
        if tx_hash.startswith("owner:"):
            nonce = tx_hash.split(":", 1)[1]
            row = self.store.get(tx_hash)
            if not row:
                raise ValueError("unknown payment")
            message = owner_message(wallet, row["total"], nonce)
        else:
            message = pay_message(wallet, tx_hash)
        if not signature or recover(message, signature) != wallet:
            raise ValueError("job call is missing a valid wallet signature")
        return wallet, tx_hash

    def run_prompt(self, body):
        if not self.payments_on():
            raise PermissionError("payment check is not on")
        if body.get("model") and body.get("model") != aivm.MODEL_NAME:
            raise ValueError("that model is not offered")
        prompt = body.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt is required")
        wallet, tx_hash = self._authorized(body)
        if not self.store.take(tx_hash, wallet):
            raise ValueError("no paid row remains")
        try:
            result = self._attempt(prompt)
        except Exception:
            try:
                result = self._attempt(prompt)
            except Exception:
                self.store.give_back(tx_hash, wallet)
                raise
        key = result.pop("session_key")
        result["sessionKey"] = key.hex()
        del key
        return result

    def _attempt(self, prompt):
        if self.runner is None:
            if not self.settings["live_jobs"]:
                raise RuntimeError("live jobs are off")
            raise RuntimeError("live jobs are off")
        return self.runner(prompt)


def make_handler(service):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _send(self, code, payload):
            raw = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _body(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode())

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/api/config":
                self._send(200, service.config())
                return
            if path == "/sample.csv":
                sample = (ROOT / "sample" / "sample.csv").resolve()
                data = sample.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
            file_path = (STATIC / rel).resolve()
            if not file_path.is_relative_to(STATIC.resolve()) or not file_path.is_file():
                self._send(404, {"error": "not found"})
                return
            data = file_path.read_bytes()
            kind = "text/plain"
            if file_path.suffix == ".html":
                kind = "text/html; charset=utf-8"
            elif file_path.suffix == ".js":
                kind = "text/javascript; charset=utf-8"
            elif file_path.suffix == ".css":
                kind = "text/css; charset=utf-8"
            elif file_path.suffix == ".svg":
                kind = "image/svg+xml"
            elif file_path.suffix == ".woff2":
                kind = "font/woff2"
            elif file_path.suffix == ".csv":
                kind = "text/csv; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            path = urlparse(self.path).path
            try:
                body = self._body()
                if path == "/api/pay":
                    self._send(200, service.open_payment(body))
                elif path == "/api/jobs":
                    out = service.run_prompt(body)
                    built = receipt.build_receipt(
                        job_id=out["job_id"],
                        model_name=aivm.MODEL_NAME,
                        model_id=out["model_id"],
                        worker=out["worker"],
                        payer=body.get("wallet"),
                        fee_wei=out["fee_wei"],
                        status=out["status"],
                        ciphertext_hash=out["ciphertext_hash"],
                        response_hash=out["response_hash"],
                        submit_tx=out.get("submit_tx"),
                        complete_tx=out.get("complete_tx"),
                        ciphertext=out["ciphertext"],
                        created_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    )
                    self._send(200, {
                        "answer": out["answer"],
                        "receipt": built,
                        "sessionKey": out["sessionKey"],
                    })
                else:
                    self._send(404, {"error": "not found"})
            except PermissionError as exc:
                self._send(403, {"error": str(exc)})
            except ValueError as exc:
                self._send(400, {"error": str(exc)})
            except Exception:
                self._send(500, {"error": "job failed"})

    return Handler


def serve(host="0.0.0.0", port=None):
    cfg = settings_from_env()

    def fetch_tx(tx_hash):
        from .pay import read_chain_payment
        return read_chain_payment(cfg["rpc"], tx_hash)

    service = Service(cfg, CreditStore(cfg["store_path"]), fetch_tx=fetch_tx)
    server = ThreadingHTTPServer((host, int(port or os.environ.get("PORT", "8080"))), make_handler(service))
    server.serve_forever()


if __name__ == "__main__":
    serve()
