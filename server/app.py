"""LightReceipt HTTP server. Logs the path only. Never logs a prompt, answer, or session key."""
import json
import os
import threading
from datetime import datetime, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import aivm, faq, receipt
from .live import build_runner
from .pay import (
    CreditStore, check_native_payment, issue_token, owner_message, pay_message,
    price_wei, recover, token_ok,
)

MAX_BODY = 64 * 1024
MAX_PROMPT = 8000
ALLOWED_ORIGIN = "https://lightreceipt.win"


def settings_from_env():
    store_path = os.environ.get("USED_TX_FILE", "").strip()
    if not store_path:
        raise RuntimeError("USED_TX_FILE is not set")
    price = os.environ.get("ROW_PRICE_LCAI", "0.025").strip() or "0.025"
    fee = os.environ.get("LCAI_PER_JOB", "0.02").strip() or "0.02"
    cap = os.environ.get("DAILY_LCAI_CAP", "2").strip() or "2"
    faq_cap = os.environ.get("FAQ_DAILY_LCAI_CAP", "1").strip() or "1"
    faq_file = os.environ.get("FAQ_SPEND_FILE", "/data/faq-spend.json").strip() or "/data/faq-spend.json"
    rpc = os.environ.get("LCAI_RPC", "https://rpc.mainnet.lightchain.ai").strip()
    return {
        "receive": os.environ.get("LIGHTRECEIPT_FEE_WALLET", "").strip().lower(),
        "owners": {w.strip().lower() for w in os.environ.get("OWNER_WALLET", "").split(",") if w.strip()},
        "price_lcai": str(Decimal(price)),
        "price_wei": price_wei(price),
        "chain_fee": str(Decimal(fee)),
        "daily_cap": str(Decimal(cap)),
        "token_secret": os.environ.get("PAYMENT_TOKEN_SECRET", ""),
        "rpc": rpc or "https://rpc.mainnet.lightchain.ai",
        "store_path": store_path,
        "live_jobs": os.environ.get("LIGHTRECEIPT_LIVE_JOBS", "") == "1",
        "faq_daily_cap": str(Decimal(faq_cap)),
        "faq_spend_file": faq_file,
        "faq_ai_live": os.environ.get("FAQ_AI_LIVE", "0").strip() == "1",
    }


class Service:
    def __init__(self, settings, store, fetch_tx=None, runner=None):
        self.settings = settings
        self.store = store
        self.fetch_tx = fetch_tx
        self.runner = runner
        self._spend_lock = threading.Lock()
        self._spend_day = ""
        self._spend_jobs = 0
        self._faq_lock = threading.Lock()
        self._faq_day = ""
        self._faq_jobs = 0
        self.faq_limit = faq.IpLimit()
        with self._spend_lock:
            self._load_spend()
        with self._faq_lock:
            self._load_faq_spend()

    def payments_on(self):
        return bool(self.settings["receive"])

    def _fee(self):
        return Decimal(str(self.settings.get("chain_fee") or "0.02"))

    def _cap(self):
        return Decimal(str(self.settings.get("daily_cap") or "2"))

    def _spend_file(self):
        raw = str(self.settings.get("store_path") or "").strip()
        if not raw:
            return None
        path = Path(raw)
        return path.with_name(path.stem + ".spend.json")

    def _jobs_today(self, today):
        if self._spend_day != today:
            return 0
        return self._spend_jobs

    def _load_spend(self):
        path = self._spend_file()
        if path is None or not path.is_file():
            return
        data = json.loads(path.read_text() or "{}")
        self._spend_day = str(data.get("day") or "")
        self._spend_jobs = int(data.get("jobs") or 0)

    def _save_spend(self):
        path = self._spend_file()
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"day": self._spend_day, "jobs": self._spend_jobs}))

    def _faq_spend_path(self):
        raw = str(self.settings.get("faq_spend_file") or "").strip()
        if not raw:
            return None
        return Path(raw)

    def _load_faq_spend(self):
        path = self._faq_spend_path()
        if path is None or not path.is_file():
            return
        try:
            data = json.loads(path.read_text() or "{}")
        except (OSError, json.JSONDecodeError):
            return
        self._faq_day = str(data.get("day") or "")
        self._faq_jobs = int(data.get("jobs") or 0)

    def _save_faq_spend(self):
        path = self._faq_spend_path()
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"day": self._faq_day, "jobs": self._faq_jobs}))

    def claim_faq_spend(self, today):
        """Count one FAQ model attempt. Separate from the batch counter."""
        fee = self._fee()
        cap = Decimal(str(self.settings.get("faq_daily_cap") or "1"))
        with self._faq_lock:
            if self._faq_day != today:
                self._faq_day = today
                self._faq_jobs = 0
            if self._faq_jobs * fee >= cap:
                return False
            self._faq_jobs += 1
            try:
                self._save_faq_spend()
            except Exception:
                self._faq_jobs -= 1
                raise
            return True

    def answer_faq(self, question, ip="unknown", now=None):
        return faq.answer_question(self, question, ip=ip, now=now)

    def room_for_job(self, today):
        with self._spend_lock:
            return self._jobs_today(today) * self._fee() < self._cap()

    def claim_spend(self, today):
        """Count one chain attempt. False when this attempt would pass the cap."""
        with self._spend_lock:
            if self._spend_day != today:
                self._spend_day = today
                self._spend_jobs = 0
            if self._spend_jobs * self._fee() >= self._cap():
                return False
            self._spend_jobs += 1
            try:
                self._save_spend()
            except Exception:
                self._spend_jobs -= 1
                raise
            return True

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
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if not self.room_for_job(today):
            raise ValueError("daily cap reached")
        if body.get("model") and body.get("model") != aivm.MODEL_NAME:
            raise ValueError("that model is not offered")
        prompt = body.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt is required")
        if len(prompt) > MAX_PROMPT:
            raise ValueError("prompt is too long")
        wallet, tx_hash = self._authorized(body)
        if not self.store.take(tx_hash, wallet):
            raise ValueError("no paid row remains")
        try:
            result = self._run_attempts(prompt, today)
        except ValueError:
            self.store.give_back(tx_hash, wallet)
            raise
        except Exception:
            self.store.give_back(tx_hash, wallet)
            raise
        key = result.pop("session_key")
        result["sessionKey"] = key.hex()
        del key
        return result

    def _run_attempts(self, prompt, today):
        if not self.claim_spend(today):
            raise ValueError("daily cap reached")
        try:
            return self._attempt(prompt)
        except Exception:
            if not self.claim_spend(today):
                raise ValueError("daily cap reached")
            return self._attempt(prompt)

    def _attempt(self, prompt):
        if self.runner is None:
            raise RuntimeError("live jobs are off")
        return self.runner(prompt)


def make_handler(service):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _cors(self):
            self.send_header("Vary", "Origin")
            if self.headers.get("Origin") == ALLOWED_ORIGIN:
                self.send_header("Access-Control-Allow-Origin", ALLOWED_ORIGIN)
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")

        def _send(self, code, payload):
            raw = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self._cors()
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _client_ip(self):
            forwarded = self.headers.get("X-Forwarded-For") or ""
            part = forwarded.split(",")[0].strip()
            if part:
                return part[:80]
            if self.client_address:
                return self.client_address[0]
            return "unknown"

        def _body(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                raise ValueError("body is too large")
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            if len(raw) > MAX_BODY:
                raise ValueError("body is too large")
            try:
                return json.loads(raw.decode())
            except (json.JSONDecodeError, UnicodeDecodeError):
                raise ValueError("body is not json")

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Cache-Control", "no-store")
            self._cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/api/config":
                self._send(200, service.config())
                return
            self._send(404, {"error": "not found"})

        def do_POST(self):
            path = urlparse(self.path).path
            try:
                body = self._body()
                if path == "/api/pay":
                    self._send(200, service.open_payment(body))
                elif path == "/api/faq":
                    self._send(200, service.answer_faq(body.get("question"), self._client_ip()))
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
            except faq.RateLimitError:
                self._send(429, {"error": "too many questions"})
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

    runner = build_runner(cfg["live_jobs"], os.environ.get("LIGHTCHAIN_PRIVATE_KEY", ""))
    service = Service(cfg, CreditStore(cfg["store_path"]), fetch_tx=fetch_tx, runner=runner)
    server = ThreadingHTTPServer((host, int(port or os.environ.get("PORT", "8080"))), make_handler(service))
    server.serve_forever()


if __name__ == "__main__":
    serve()
