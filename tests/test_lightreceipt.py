"""Offline tests. No network, no key, no job is sent."""
import json
import os
import tempfile
import threading
import unittest
import unittest.mock
import http.client
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from eth_account import Account
from eth_hash.auto import keccak

from server.aivm import CAP_WEI, MODEL_NAME, OneDraw, allowance_for_job, claim_if_due
from server.app import ALLOWED_ORIGIN, MAX_BODY, Service, make_handler, settings_from_env
from server.crypto import aes_decrypt, aes_encrypt, decode_pubkey, ecdh_wrap
from server.live import (
    GAS_CAP_WEI, GAS_LIMIT, GatewaySession, JOB_COMPLETED, RpcChain, blob_ciphertext,
    build_runner, claim_timeout_data, claim_timeout_sender, ciphertext_from_completion,
    parse_job_completed, require_delegate, selector, set_allowance, wait_for_completion,
)
from server.setup_wallet import (
    ALLOWANCE_GAS, DEPOSIT_GAS, MIN_NATIVE_WEI, ValueChain, format_report, fund, lcai_to_wei,
)
from server.pay import CreditStore, check_native_payment, pay_message, payment_fields, price_wei, rows_covered
from server.receipt import FORMAT_ID, NOTICE, build_receipt
from server.verify import check_receipt

os.environ.setdefault("LIGHTCHAIN_PRIVATE_KEY", "")


def _pub():
    from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, generate_private_key
    nums = generate_private_key(SECP256R1()).public_key().public_numbers()
    return b"\x04" + nums.x.to_bytes(32, "big") + nums.y.to_bytes(32, "big")


class CryptoTests(unittest.TestCase):
    def test_round_trip(self):
        key = b"k" * 32
        blob = aes_encrypt(key, b"blue ceramic mug")
        self.assertEqual(aes_decrypt(key, blob), b"blue ceramic mug")

    def test_wrap_length(self):
        sealed = ecdh_wrap(b"s" * 32, _pub())
        self.assertGreater(len(sealed), 65 + 12 + 16)
        decode_pubkey("0x" + _pub().hex())


class VerifyTests(unittest.TestCase):
    def test_match_and_flags(self):
        raw = b"answer-bytes"
        digest = "0x" + keccak(raw).hex()
        receipt = build_receipt(
            job_id=7, model_name=MODEL_NAME, model_id="0xabc", worker="0x" + "ab" * 20,
            payer="0x" + "cd" * 20, fee_wei=20000000000000000, status="completed",
            ciphertext_hash=digest, response_hash="0x" + "11" * 32,
            submit_tx="0x01", complete_tx="0x02", ciphertext=raw,
            created_at="2026-12-10T00:00:00Z",
        )
        self.assertEqual(receipt["format"], FORMAT_ID)
        self.assertNotIn("sessionKey", receipt)
        self.assertEqual(receipt["notice"], NOTICE)
        chain = {"ciphertextHash": digest, "worker": receipt["worker"], "chainId": 9200}
        self.assertEqual(check_receipt(receipt, chain)["result"], "MATCH")
        bad = dict(receipt, format="orcaproof.receipt/1")
        self.assertEqual(check_receipt(bad, chain)["result"], "FLAG")
        missing = dict(receipt)
        missing.pop("notice")
        self.assertEqual(check_receipt(missing, chain)["result"], "FLAG")
        wrong = dict(chain, ciphertextHash="0x" + "22" * 32)
        self.assertEqual(check_receipt(receipt, wrong)["result"], "NO MATCH")


class PayMathTests(unittest.TestCase):
    def test_rows_and_native_check(self):
        one = price_wei("0.025")
        self.assertEqual(rows_covered(price_wei("0.05"), one), 2)
        self.assertEqual(rows_covered(price_wei("0.024"), one), 0)
        payer = "0x" + "11" * 20
        receive = "0x" + "22" * 20
        count = check_native_payment(
            {"from": payer, "to": receive, "value": price_wei("0.05")},
            {"status": 1}, payer, receive, one,
        )
        self.assertEqual(count, 2)
        with self.assertRaises(ValueError):
            check_native_payment(
                {"from": payer, "to": "0x" + "33" * 20, "value": one},
                {"status": 1}, payer, receive, one,
            )


class DrawTests(unittest.TestCase):
    def test_one_draw_and_cap(self):
        self.assertNotIn("while", Path("server/aivm.py").read_text())
        self.assertNotIn("KEIKO_NODE", Path("server/aivm.py").read_text())
        calls = []
        pub = "0x" + _pub().hex()
        answer = aes_encrypt(b"z" * 32, b"ok")

        def post(path, body):
            calls.append(path)
            if path.endswith("/request"):
                return {"worker": "0x" + "aa" * 20, "reqId": "9", "workerEncryptionKey": pub, "disputerEncryptionKey": pub}
            if path.endswith("/keys"):
                return {"sessionId": "s1"}
            if path == "/api/blobs":
                return {"blobHashes": ["0xb"]}
            if path.endswith("/messages"):
                return {"jobId": "4", "txHash": "0xsub"}
            raise AssertionError(path)

        allowances = []
        done = {
            "worker": "0x" + "aa" * 20,
            "completeTx": "0xdone",
            "ciphertext": answer,
            "ciphertextHash": "0x" + keccak(answer).hex(),
            "responseHash": "0x" + "44" * 32,
            "feeWei": 20000000000000000,
            "status": "completed",
        }
        # The answer was encrypted with a key the runner creates, so decrypt would fail.
        # Swap fetch to encrypt with the key the runner will not know. Instead, patch
        # fetch to return ciphertext the runner can decrypt by intercepting inside run.
        out = {"key": None}

        def fetch(_job):
            return done

        # Run once and replace done ciphertext after we cannot know the key.
        # Use a custom subclass for the decrypt step by pre-seeding is not possible.
        # So fetch_completed is called after the key exists. Monkeypatch aes path by
        # making fetch close over nothing and OneDraw.run_job decrypt whatever we put
        # only if we encrypt after key creation. The method creates the key internally.
        # Test the draw and the allowance here, and a decrypt round trip separately.
        drawn = OneDraw().draw_once(post, "0xmodel")
        self.assertEqual(sum(1 for c in calls if c.endswith("/request")), 1)
        self.assertEqual(drawn["worker"], "0x" + "aa" * 20)
        self.assertEqual(allowance_for_job(), CAP_WEI)
        self.assertNotEqual(allowance_for_job() * 2, allowance_for_job())

    def test_claim_waits_for_deadline(self):
        sent = []
        self.assertFalse(claim_if_due(10, 10, 4, sent.append))
        self.assertEqual(sent, [])
        self.assertTrue(claim_if_due(11, 10, 4, sent.append))
        self.assertEqual(sent, [4])


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.account = Account.create()
        self.receive = "0x" + "22" * 20
        self.store = CreditStore(Path(self.tmp.name) / "used.json")
        self.runs = []

        def runner(prompt):
            self.runs.append(len(prompt))
            if getattr(self, "failures", 0):
                self.failures -= 1
                raise RuntimeError("failed")
            raw = b"answer"
            return {
                "session_key": b"k" * 32,
                "worker": "0x" + "aa" * 20,
                "job_id": "4",
                "model_id": "0xmodel",
                "submit_tx": "0xsub",
                "complete_tx": "0xdone",
                "ciphertext": raw,
                "ciphertext_hash": "0x" + keccak(raw).hex(),
                "response_hash": "0x" + "44" * 32,
                "fee_wei": 20000000000000000,
                "answer": "answer",
                "status": "completed",
            }

        self.service = Service(
            {
                "receive": self.receive,
                "owners": set(),
                "price_lcai": "0.025",
                "price_wei": price_wei("0.025"),
                "chain_fee": "0.02",
                "token_secret": "test-secret",
                "rpc": "http://127.0.0.1",
                "store_path": str(Path(self.tmp.name) / "used.json"),
                "live_jobs": False,
            },
            self.store,
            fetch_tx=self._fetch,
            runner=runner,
        )
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.service))
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.tx_value = price_wei("0.05")

    def tearDown(self):
        self.httpd.shutdown()
        self.tmp.cleanup()

    def _fetch(self, tx_hash):
        return (
            {"from": self.account.address, "to": self.receive, "value": self.tx_value},
            {"status": 1},
        )

    def _post(self, path, body):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode())
            finally:
                exc.close()

    def _pay(self, tx="0xabc"):
        message = pay_message(self.account.address, tx)
        signed = Account.sign_message(
            __import__("eth_account").messages.encode_defunct(text=message),
            self.account.key,
        ).signature.hex()
        code, body = self._post("/api/pay", {
            "wallet": self.account.address,
            "tx": tx,
            "signature": signed,
        })
        self.assertEqual(code, 200, body)
        body["signature"] = signed
        return body

    def test_two_rows_then_stop(self):
        paid = self._pay()
        self.assertEqual(paid["rows"], 2)
        for _ in range(2):
            code, body = self._post("/api/jobs", {
                "wallet": self.account.address,
                "tx": paid["tx"],
                "signature": paid["signature"],
                "prompt": "blue ceramic mug",
                "token": paid["token"],
            })
            self.assertEqual(code, 200, body)
            self.assertNotIn("sessionKey", body["receipt"])
            self.assertEqual(body["receipt"]["notice"], NOTICE)
            self.assertEqual(len(body["sessionKey"]), 64)
        code, body = self._post("/api/jobs", {
            "wallet": self.account.address,
            "tx": paid["tx"],
            "token": paid["token"],
            "prompt": "again",
        })
        self.assertEqual(code, 400)
        code, _ = self._post("/api/pay", {
            "wallet": self.account.address,
            "tx": paid["tx"],
            "signature": paid["signature"],
        })
        self.assertEqual(code, 400)

    def test_job_without_signature_is_rejected(self):
        paid = self._pay("0xdef")
        code, body = self._post("/api/jobs", {
            "wallet": self.account.address,
            "tx": paid["tx"],
            "prompt": "no signature",
        })
        self.assertEqual(code, 400)
        self.assertIn("signature", body["error"])

    def test_failed_twice_returns_the_count(self):
        paid = self._pay("0xaaa")
        self.failures = 2
        code, _ = self._post("/api/jobs", {
            "wallet": self.account.address,
            "tx": paid["tx"],
            "signature": paid["signature"],
            "prompt": "row",
        })
        self.assertEqual(code, 500)
        self.assertEqual(_["error"], "job failed")
        self.failures = 0
        code, body = self._post("/api/jobs", {
            "wallet": self.account.address,
            "tx": paid["tx"],
            "signature": paid["signature"],
            "prompt": "row",
        })
        self.assertEqual(code, 200, body)

    def test_other_model_is_off(self):
        paid = self._pay("0xbbb")
        code, _ = self._post("/api/jobs", {
            "wallet": self.account.address,
            "tx": paid["tx"],
            "signature": paid["signature"],
            "prompt": "row",
            "model": "other-model",
        })
        self.assertEqual(code, 400)

    def test_payments_off_blocks_jobs(self):
        self.service.settings["receive"] = ""
        code, body = self._post("/api/jobs", {
            "wallet": self.account.address,
            "tx": "0x1",
            "prompt": "row",
            "signature": "0x",
        })
        self.assertEqual(code, 403)
        self.assertIn("not on", body["error"])

    def test_daily_cap_refuses_before_taking_a_row(self):
        paid = self._pay("0xcap")
        self.service.settings["daily_cap"] = "0.02"
        self.service.settings["chain_fee"] = "0.02"
        code, body = self._post("/api/jobs", {
            "wallet": self.account.address,
            "tx": paid["tx"],
            "signature": paid["signature"],
            "prompt": "one",
        })
        self.assertEqual(code, 200, body)
        left = self.store.get(paid["tx"])["remaining"]
        code, body = self._post("/api/jobs", {
            "wallet": self.account.address,
            "tx": paid["tx"],
            "signature": paid["signature"],
            "prompt": "two",
        })
        self.assertEqual(code, 400)
        self.assertEqual(body["error"], "daily cap reached")
        self.assertEqual(self.store.get(paid["tx"])["remaining"], left)

    def test_retry_counts_two_and_survives_a_new_service(self):
        paid = self._pay("0xretrycap")
        self.service.settings["daily_cap"] = "0.04"
        self.service.settings["chain_fee"] = "0.02"
        self.failures = 1
        code, body = self._post("/api/jobs", {
            "wallet": self.account.address,
            "tx": paid["tx"],
            "signature": paid["signature"],
            "prompt": "retry",
        })
        self.assertEqual(code, 200, body)
        left = self.store.get(paid["tx"])["remaining"]
        spend = json.loads(Path(self.service.settings["store_path"]).with_name(
            Path(self.service.settings["store_path"]).stem + ".spend.json"
        ).read_text())
        self.assertEqual(spend["jobs"], 2)
        restarted = Service(
            self.service.settings, self.store, fetch_tx=self._fetch, runner=self.service.runner,
        )
        with self.assertRaises(ValueError) as caught:
            restarted.run_prompt({
                "wallet": self.account.address,
                "tx": paid["tx"],
                "signature": paid["signature"],
                "prompt": "next",
            })
        self.assertEqual(str(caught.exception), "daily cap reached")
        self.assertEqual(self.store.get(paid["tx"])["remaining"], left)

    def test_retry_with_no_room_returns_the_row(self):
        paid = self._pay("0xretryfull")
        self.service.settings["daily_cap"] = "0.02"
        self.service.settings["chain_fee"] = "0.02"
        self.failures = 1
        left = self.store.get(paid["tx"])["remaining"]
        code, body = self._post("/api/jobs", {
            "wallet": self.account.address,
            "tx": paid["tx"],
            "signature": paid["signature"],
            "prompt": "once",
        })
        self.assertEqual(code, 400)
        self.assertEqual(body["error"], "daily cap reached")
        self.assertNotIn("once", body["error"])
        self.assertEqual(self.store.get(paid["tx"])["remaining"], left)

    def test_value_error_on_both_attempts_returns_the_row(self):
        paid = self._pay("0xbad")
        calls = {"n": 0}

        def boom(_prompt):
            calls["n"] += 1
            raise ValueError("bad data")

        self.service.runner = boom
        left = self.store.get(paid["tx"])["remaining"]
        code, body = self._post("/api/jobs", {
            "wallet": self.account.address,
            "tx": paid["tx"],
            "signature": paid["signature"],
            "prompt": "row text",
        })
        self.assertEqual(calls["n"], 2)
        self.assertEqual(code, 400)
        self.assertEqual(body["error"], "bad data")
        self.assertNotIn("row text", body["error"])
        self.assertEqual(self.store.get(paid["tx"])["remaining"], left)

    def test_long_prompt_is_rejected_before_take(self):
        paid = self._pay("0xlong")
        left = self.store.get(paid["tx"])["remaining"]
        code, body = self._post("/api/jobs", {
            "wallet": self.account.address,
            "tx": paid["tx"],
            "signature": paid["signature"],
            "prompt": "x" * 8001,
        })
        self.assertEqual(code, 400)
        self.assertEqual(body["error"], "prompt is too long")
        self.assertNotIn("x" * 20, body["error"])
        self.assertEqual(self.store.get(paid["tx"])["remaining"], left)

    def test_large_body_is_rejected(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=3)
        conn.request("POST", "/api/jobs", body=b"{}", headers={
            "Content-Type": "application/json",
            "Content-Length": str(MAX_BODY + 1),
        })
        resp = conn.getresponse()
        raw = resp.read()
        self.assertEqual(resp.status, 400)
        self.assertEqual(json.loads(raw.decode())["error"], "body is too large")
        conn.close()

    def test_cors_allows_only_the_site_origin(self):
        self.assertEqual(ALLOWED_ORIGIN, "https://lightreceipt.win")
        req = urllib.request.Request(self.base + "/api/config", headers={"Origin": ALLOWED_ORIGIN})
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), ALLOWED_ORIGIN)
        req = urllib.request.Request(self.base + "/api/config", headers={"Origin": "https://example.com"})
        with urllib.request.urlopen(req) as resp:
            self.assertIsNone(resp.headers.get("Access-Control-Allow-Origin"))

    def test_root_is_not_a_page(self):
        req = urllib.request.Request(self.base + "/")
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(req)
        self.assertEqual(caught.exception.code, 404)
        caught.exception.close()



class ChainFieldTests(unittest.TestCase):
    def test_payment_fields_parse_hex_and_reject_other_chains(self):
        tx = {"from": "0x" + "11" * 20, "to": "0x" + "22" * 20, "value": hex(price_wei("0.025"))}
        got_tx, got_receipt = payment_fields(tx, {"status": "0x1"}, "0x23f0")
        self.assertEqual(got_tx["value"], price_wei("0.025"))
        self.assertEqual(got_receipt["status"], 1)
        with self.assertRaises(ValueError):
            payment_fields(tx, {"status": "0x1"}, 1)


class RunJobTests(unittest.TestCase):
    def test_run_job_draws_once_and_caps_one_job(self):
        key = b"z" * 32
        pub = "0x" + _pub().hex()
        calls = []
        allowances = []

        def post(path, body):
            calls.append(path)
            if path.endswith("/request"):
                return {
                    "worker": "0x" + "aa" * 20,
                    "reqId": "9",
                    "workerEncryptionKey": pub,
                    "disputerEncryptionKey": pub,
                }
            if path.endswith("/keys"):
                return {"sessionId": "s1"}
            if path == "/api/blobs":
                return {"blobHashes": ["0xb"]}
            if path.endswith("/messages"):
                return {"jobId": "4", "txHash": "0xsub"}
            raise AssertionError(path)

        def fetch(_job):
            raw = aes_encrypt(key, b"ok")
            return {
                "worker": "0x" + "aa" * 20,
                "completeTx": "0xdone",
                "ciphertext": raw,
                "ciphertextHash": "0x" + keccak(raw).hex(),
                "responseHash": "0x" + "44" * 32,
                "feeWei": 20000000000000000,
                "status": "completed",
            }

        import server.aivm as aivm_mod
        real = aivm_mod.secrets.token_bytes

        def token_bytes(n):
            if n == 32:
                return key
            return real(n)

        with unittest.mock.patch.object(aivm_mod.secrets, "token_bytes", side_effect=token_bytes):
            out = OneDraw().run_job(post, allowances.append, fetch, "0xmodel", "blue ceramic mug")
        self.assertEqual(allowances, [CAP_WEI])
        self.assertEqual(sum(1 for path in calls if path.endswith("/request")), 1)
        self.assertEqual(out["answer"], "ok")
        self.assertNotIn("prompt", out)


class PageTests(unittest.TestCase):
    def test_pages_do_not_call_a_draw_loop_or_our_api_from_verify(self):
        page = Path("static/app.js").read_text()
        verify = Path("static/verify.js").read_text()
        html = Path("static/index.html").read_text()
        self.assertNotIn("KEIKO_NODE", page + verify + html)
        self.assertNotIn("/api/", verify)
        self.assertIn(NOTICE, verify)
        self.assertIn(FORMAT_ID, verify)
        self.assertIn("#5B4BFF", html)
        self.assertIn("#14152C", html)
        self.assertIn("symbol-light.svg", html)
        readme = Path("README.md").read_text()
        samples = "\n".join(path.read_text() for path in Path("static/samples").glob("*.csv"))
        blob = (page + verify + html + readme + samples).lower()
        self.assertNotIn("upload questions", blob)
        self.assertIn("Proof of AI work", html)
        self.assertIn("https://api.lightreceipt.win", Path("static/config.js").read_text())
        self.assertEqual(Path("static/CNAME").read_text().strip(), "lightreceipt.win")
        for name in ("server/app.py", "README.md", ".env.example", "docs/HANDOFF.md"):
            src = Path(name).read_text()
            self.assertNotIn("KEIKO_RECEIVE_WALLET", src)
            self.assertNotIn("KEIKO_RPC_URL", src)
            self.assertNotIn("AIVM_GATEWAY", src)



class SettingsTests(unittest.TestCase):
    def test_used_tx_file_is_required(self):
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                settings_from_env()
        with unittest.mock.patch.dict(os.environ, {"USED_TX_FILE": "  "}, clear=True):
            with self.assertRaises(RuntimeError):
                settings_from_env()

    def test_fee_wallet_and_rpc_names(self):
        env = {
            "USED_TX_FILE": "/data/used-tx.json",
            "LIGHTRECEIPT_FEE_WALLET": "0x" + "ab" * 20,
            "LCAI_RPC": "https://rpc.example",
            "DAILY_LCAI_CAP": "",
            "LCAI_PER_JOB": "",
        }
        with unittest.mock.patch.dict(os.environ, env, clear=True):
            cfg = settings_from_env()
        self.assertEqual(cfg["store_path"], "/data/used-tx.json")
        self.assertEqual(cfg["receive"], "0x" + "ab" * 20)
        self.assertEqual(cfg["rpc"], "https://rpc.example")
        self.assertEqual(cfg["daily_cap"], "2")
        self.assertEqual(cfg["chain_fee"], "0.02")
        self.assertFalse(cfg["live_jobs"])


class _FakeChain:
    def __init__(self, allowance, gas_price):
        self._allowance = allowance
        self._gas = gas_price
        self.sent = []

    def allowance(self, delegate):
        return self._allowance

    def gas_price(self):
        return self._gas

    def send(self, data, gas, gas_price):
        self.sent.append(data)
        return "0xsent"


def _pack_blob(cipher):
    payload = len(cipher).to_bytes(4, "big") + cipher
    pad = (31 - (len(payload) % 31)) % 31
    buf = payload + b"\x00" * pad
    blob = bytearray(131072)
    pos = 0
    for i in range(0, len(buf), 31):
        blob[pos + 1:pos + 32] = buf[i:i + 31]
        pos += 32
    return bytes(blob)


class LiveTests(unittest.TestCase):
    def test_gateway_auth_sends_bearer_after_one_challenge(self):
        calls = []
        pub = "0x" + _pub().hex()

        def http(method, path, body, headers):
            calls.append((method, path, dict(headers or {})))
            if path.startswith("/api/auth/challenge"):
                return 200, {"message": "sign this"}
            if path == "/api/auth/verify":
                self.assertEqual(body["signature"], "0xsig")
                return 200, {"token": "jwt-test"}
            if path == "/api/sessions/sortition/request":
                return 200, {
                    "worker": "0x" + "aa" * 20,
                    "reqId": "9",
                    "workerEncryptionKey": pub,
                    "disputerEncryptionKey": pub,
                }
            raise AssertionError(path)

        session = GatewaySession("0x" + "11" * 20, lambda message: "0xsig", http)
        drawn = OneDraw().draw_once(session.post, "0xmodel")
        self.assertEqual(drawn["reqId"], "9")
        self.assertEqual(sum(1 for row in calls if "challenge" in row[1]), 1)
        self.assertEqual(sum(1 for row in calls if row[1] == "/api/auth/verify"), 1)
        self.assertEqual(calls[-1][2].get("Authorization"), "Bearer jwt-test")

    def test_set_allowance_skips_a_matching_cap_and_refuses_high_gas(self):
        ready = _FakeChain(CAP_WEI, 1)
        self.assertIsNone(set_allowance(ready, "0x" + "ab" * 20))
        self.assertEqual(ready.sent, [])
        hot = _FakeChain(0, (GAS_CAP_WEI // GAS_LIMIT) + 1)
        with self.assertRaises(RuntimeError):
            set_allowance(hot, "0x" + "ab" * 20)
        self.assertEqual(hot.sent, [])

    def test_require_delegate_stops_without_a_deposit(self):
        ok = {"delegateAuthorized": True, "delegate": "0x" + "aa" * 20, "balance": CAP_WEI}
        self.assertEqual(require_delegate(ok), "0x" + "aa" * 20)
        with self.assertRaises(RuntimeError):
            require_delegate(dict(ok, delegateAuthorized=False))
        with self.assertRaises(RuntimeError):
            require_delegate(dict(ok, delegate=""))
        with self.assertRaises(RuntimeError):
            require_delegate(dict(ok, balance=CAP_WEI - 1))

    def test_blob_round_trip_and_job_log(self):
        cipher = b"\x01" * 40
        blob = _pack_blob(cipher)
        self.assertEqual(blob_ciphertext(blob), cipher)
        response = b"\x11" * 32
        log = {
            "data": "0x" + response.hex() + keccak(cipher).hex(),
            "topics": [
                JOB_COMPLETED,
                "0x" + (4).to_bytes(32, "big").hex(),
                "0x" + ("00" * 12) + ("ab" * 20),
            ],
            "blockNumber": "0x64",
            "transactionHash": "0xdone",
        }
        parsed = parse_job_completed(log)
        self.assertEqual(parsed["responseHash"], "0x" + response.hex())
        self.assertEqual(parsed["ciphertextHash"], "0x" + keccak(cipher).hex())
        self.assertEqual(parsed["worker"], "0x" + "ab" * 20)
        self.assertEqual(parsed["blockNumber"], 100)

        def get_block(n):
            if n != 5:
                return {"transactions": []}
            return {
                "parentBeaconBlockRoot": "0x" + "22" * 32,
                "transactions": [{"blobVersionedHashes": [parsed["responseHash"]]}],
            }

        def beacon_get(path, params):
            if path.endswith("/headers"):
                return {"data": [{"header": {"message": {"slot": "9"}}}]}
            return {"data": ["0x" + blob.hex()]}

        found = ciphertext_from_completion(
            {
                "responseHash": parsed["responseHash"],
                "ciphertextHash": "0x" + keccak(cipher).hex(),
                "blockNumber": 5,
            },
            get_block,
            beacon_get,
        )
        self.assertEqual(found, cipher)

    def test_wait_pauses_only_after_an_empty_read(self):
        pauses = []
        logs = wait_for_completion(lambda: [{"ok": 1}], 3, lambda: pauses.append(1))
        self.assertEqual(pauses, [])
        self.assertEqual(logs, [{"ok": 1}])
        state = {"n": 0}

        def get_logs():
            state["n"] += 1
            if state["n"] == 1:
                return []
            return [{"ok": 1}]

        pauses = []
        logs = wait_for_completion(get_logs, 3, lambda: pauses.append(1))
        self.assertEqual(pauses, [1])
        self.assertEqual(logs, [{"ok": 1}])

    def test_claim_sends_calldata_only_after_the_deadline(self):
        chain = _FakeChain(0, 1)
        sender = claim_timeout_sender(chain)
        self.assertFalse(claim_if_due(10, 10, 7, sender))
        self.assertEqual(chain.sent, [])
        self.assertTrue(claim_if_due(11, 10, 7, sender))
        self.assertEqual(len(chain.sent), 1)
        self.assertEqual(chain.sent[0], claim_timeout_data(7))
        self.assertTrue(chain.sent[0].startswith(selector("claimTimeout(uint256)")))

    def test_build_runner_stays_off_and_is_not_called(self):
        self.assertIsNone(build_runner(False, "ab" * 32))
        self.assertIsNone(build_runner(True, ""))
        self.assertIsNone(build_runner(True, "   "))
        key = Account.create().key.hex()
        fn = build_runner(True, key)
        self.assertTrue(callable(fn))
        src = Path("server/live.py").read_text()
        self.assertNotIn("KEIKO_NODE", src)
        self.assertNotIn("aivm_client", src)
        self.assertNotIn("Agent Chat", src)
        self.assertNotIn("while", src)

    def test_rpc_send_uses_a_fake_chain(self):
        account = Account.create()
        seen = []

        def rpc(method, params):
            seen.append(method)
            if method == "eth_getTransactionCount":
                return "0x3"
            if method == "eth_sendRawTransaction":
                self.assertTrue(str(params[0]).startswith("0x"))
                return "0xabc"
            raise AssertionError(method)

        chain = RpcChain(rpc, account.key, account.address)
        with self.assertRaises(RuntimeError):
            chain.send(b"\x01", GAS_LIMIT, (GAS_CAP_WEI // GAS_LIMIT) + 1)
        self.assertEqual(seen, [])
        out = chain.send(claim_timeout_data(4), GAS_LIMIT, 1)
        self.assertEqual(out, "0xabc")
        self.assertEqual(seen, ["eth_getTransactionCount", "eth_sendRawTransaction"])



class _SetupChain:
    def __init__(self, native, price):
        self.native = native
        self.price = price
        self.allowance_wei = 0
        self.sent = []

    def native_wei(self):
        return self.native

    def gas_price(self):
        return self.price

    def allowance(self, delegate):
        return self.allowance_wei

    def send(self, data, gas, price, value):
        self.sent.append((bytes(data), gas, price, int(value)))
        if bytes(data).startswith(selector("setDelegateAllowance(address,uint256)")):
            self.allowance_wei = int.from_bytes(bytes(data)[-32:], "big")
        return "0x" + ("%02x" % len(self.sent)) * 32


def _setup_balances(first, later):
    state = {"n": 0}

    def get_balance():
        state["n"] += 1
        if state["n"] == 1:
            return first
        return later

    return get_balance, state


class SetupTests(unittest.TestCase):
    def test_deposit_amount_is_required_and_exact(self):
        with self.assertRaises(RuntimeError):
            lcai_to_wei("")
        with self.assertRaises(RuntimeError):
            lcai_to_wei("  ")
        with self.assertRaises(RuntimeError):
            lcai_to_wei("0")
        self.assertEqual(lcai_to_wei("9.5"), 9_500_000_000_000_000_000)

    def test_new_delegate_deposits_and_authorizes_then_caps(self):
        delegate = "0x" + "ab" * 20
        deposit = lcai_to_wei("9.5")
        chain = _SetupChain(10 * 10**18, 1)
        later = {"delegate": delegate, "delegateAuthorized": True, "balance": deposit}
        get_balance, state = _setup_balances(
            {"delegate": delegate, "delegateAuthorized": False, "balance": 0},
            later,
        )
        pauses = []
        calls = []

        def http(method, path, body, headers):
            calls.append((method, path, dict(headers or {})))
            if path.startswith("/api/auth/challenge"):
                return 200, {"message": "sign this"}
            if path == "/api/auth/verify":
                return 200, {"token": "jwt-test"}
            if path == "/api/balance":
                return 200, get_balance()
            raise AssertionError(path)

        session = GatewaySession("0x" + "11" * 20, lambda message: "0xsig", http)
        result = fund(lambda: session.get_json("/api/balance"), chain, deposit, lambda: pauses.append(1))
        self.assertEqual(pauses, [])
        self.assertEqual(len(chain.sent), 2)
        self.assertTrue(chain.sent[0][0].startswith(selector("depositAndAuthorize(address)")))
        self.assertEqual(chain.sent[0][1], DEPOSIT_GAS)
        self.assertEqual(chain.sent[0][3], deposit)
        self.assertTrue(chain.sent[1][0].startswith(selector("setDelegateAllowance(address,uint256)")))
        self.assertEqual(chain.sent[1][1], ALLOWANCE_GAS)
        self.assertEqual(chain.sent[1][3], 0)
        self.assertEqual(int.from_bytes(chain.sent[1][0][-32:], "big"), CAP_WEI)
        self.assertTrue(result["delegateAuthorized"])
        self.assertEqual(result["prepaid"], deposit)
        self.assertEqual(result["allowance"], CAP_WEI)
        self.assertEqual(sum(1 for row in calls if "challenge" in row[1]), 1)
        self.assertEqual(calls[-1][2].get("Authorization"), "Bearer jwt-test")
        report = format_report(result)
        self.assertIn("prepaid %s" % deposit, report)
        self.assertIn("delegateAuthorized true", report)
        self.assertNotIn("private", report.lower())

    def test_authorized_delegate_uses_plain_deposit(self):
        delegate = "0x" + "cd" * 20
        deposit = lcai_to_wei("9.5")
        chain = _SetupChain(deposit + MIN_NATIVE_WEI, 1)
        get_balance, _state = _setup_balances(
            {"delegate": delegate, "delegateAuthorized": True, "balance": 0},
            {"delegate": delegate, "delegateAuthorized": True, "balance": deposit},
        )
        result = fund(get_balance, chain, deposit, lambda: None)
        self.assertEqual(chain.sent[0][0], selector("deposit()"))
        self.assertEqual(chain.sent[0][3], deposit)
        self.assertEqual(result["allowance"], CAP_WEI)

    def test_missing_delegate_and_high_gas_and_low_native_send_nothing(self):
        deposit = lcai_to_wei("9.5")
        chain = _SetupChain(10 * 10**18, 1)
        with self.assertRaises(RuntimeError):
            fund(lambda: {"delegate": "", "delegateAuthorized": False, "balance": 0}, chain, deposit, lambda: None)
        with self.assertRaises(RuntimeError):
            fund(lambda: {"delegate": "0x1234", "delegateAuthorized": False, "balance": 0}, chain, deposit, lambda: None)
        self.assertEqual(chain.sent, [])
        hot = _SetupChain(10 * 10**18, (GAS_CAP_WEI // DEPOSIT_GAS) + 1)
        with self.assertRaises(RuntimeError):
            fund(
                lambda: {"delegate": "0x" + "ab" * 20, "delegateAuthorized": False, "balance": 0},
                hot, deposit, lambda: None,
            )
        self.assertEqual(hot.sent, [])
        short = _SetupChain(deposit + MIN_NATIVE_WEI - 1, 1)
        with self.assertRaises(RuntimeError):
            fund(
                lambda: {"delegate": "0x" + "ab" * 20, "delegateAuthorized": False, "balance": 0},
                short, deposit, lambda: None,
            )
        self.assertEqual(short.sent, [])

    def test_balance_is_reread_until_it_shows_the_deposit(self):
        delegate = "0x" + "ab" * 20
        deposit = lcai_to_wei("1")
        chain = _SetupChain(deposit + MIN_NATIVE_WEI, 1)
        seen = {"n": 0}

        def get_balance():
            seen["n"] += 1
            if seen["n"] < 4:
                return {"delegate": delegate, "delegateAuthorized": False, "balance": 0}
            return {"delegate": delegate, "delegateAuthorized": True, "balance": deposit}

        pauses = []
        result = fund(get_balance, chain, deposit, lambda: pauses.append(1))
        self.assertEqual(pauses, [1, 1])
        self.assertEqual(seen["n"], 4)
        self.assertEqual(result["prepaid"], deposit)
        self.assertEqual(len(result["txs"]), 2)

    def test_value_chain_signs_the_deposit_value_on_a_fake_rpc(self):
        account = Account.create()
        seen = []

        def rpc(method, params):
            seen.append((method, params))
            if method == "eth_getTransactionCount":
                return "0x2"
            if method == "eth_sendRawTransaction":
                return "0x" + "44" * 32
            raise AssertionError(method)

        chain = ValueChain(rpc, account.key)
        data = selector("deposit()")
        out = chain.send(data, DEPOSIT_GAS, 1, lcai_to_wei("9.5"))
        self.assertEqual(out, "0x" + "44" * 32)
        raw = seen[-1][1][0]
        self.assertTrue(str(raw).startswith("0x"))
        with self.assertRaises(RuntimeError):
            chain.send(data, DEPOSIT_GAS, (GAS_CAP_WEI // DEPOSIT_GAS) + 1, 1)
        self.assertEqual(ALLOWANCE_GAS, 120_000)




if __name__ == "__main__":
    unittest.main()
