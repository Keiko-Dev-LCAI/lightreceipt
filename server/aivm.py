"""One Lightchain draw. Accept whichever worker is drawn. Never a second draw."""
import secrets

from .crypto import aes_decrypt, aes_encrypt, decode_pubkey, ecdh_wrap

MODEL_NAME = "llama3-8b"
CAP_WEI = 49_000_000_000_000_000  # 0.049 LCAI, one job, never a whole run
GATEWAY = "https://chat-api.mainnet.lightchain.ai"


def allowance_for_job():
    return CAP_WEI


class OneDraw:
    """post(path, body) is called for the draw exactly once. There is no retry loop."""

    def draw_once(self, post, model_id):
        got = post("/api/sessions/sortition/request", {"modelId": model_id})
        worker = (got.get("worker") or "").lower()
        req_id = got.get("reqId") or got.get("requestId")
        if not worker or not req_id:
            raise RuntimeError("draw returned no worker")
        return got

    def run_job(self, post, set_allowance, fetch_completed, model_id, prompt):
        set_allowance(allowance_for_job())
        drawn = self.draw_once(post, model_id)
        session_key = secrets.token_bytes(32)
        enc_worker = ecdh_wrap(session_key, decode_pubkey(drawn["workerEncryptionKey"]))
        enc_disputer = ecdh_wrap(session_key, decode_pubkey(drawn["disputerEncryptionKey"]))
        req_id = drawn.get("reqId") or drawn.get("requestId")
        opened = post("/api/sessions/sortition/%s/keys" % req_id, {
            "encWorkerKey": "0x" + enc_worker.hex(),
            "encDisputerKey": "0x" + enc_disputer.hex(),
        })
        cipher_prompt = aes_encrypt(session_key, prompt.encode())
        blob = post("/api/blobs", {
            "data": __import__("base64").b64encode(cipher_prompt).decode(),
            "sessionId": str(opened["sessionId"]),
        })
        submitted = post("/api/sessions/%s/messages" % opened["sessionId"], {
            "blobHash": blob["blobHashes"][0],
        })
        done = fetch_completed(submitted["jobId"])
        answer = aes_decrypt(session_key, done["ciphertext"]).decode()
        return {
            "session_key": session_key,
            "worker": (done.get("worker") or drawn["worker"]).lower(),
            "job_id": submitted["jobId"],
            "model_id": model_id,
            "submit_tx": submitted.get("txHash"),
            "complete_tx": done.get("completeTx"),
            "ciphertext": done["ciphertext"],
            "ciphertext_hash": done["ciphertextHash"],
            "response_hash": done["responseHash"],
            "fee_wei": int(done.get("feeWei") or 0),
            "answer": answer,
            "status": done.get("status") or "completed",
        }


def claim_if_due(now, deadline, job_id, sender):
    """The server wallet calls claimTimeout only after the deadline. No coin leaves the receive wallet."""
    if now <= deadline:
        return False
    sender(int(job_id))
    return True
