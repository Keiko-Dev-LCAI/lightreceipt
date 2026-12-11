"""Receipt file. The session key is never a field of this object."""
FORMAT_ID = "lightreceipt.receipt/1"
JOB_REGISTRY = "0xfB15F90298e4CcD7106E76fFB5e520315cC42B0b"
CHAIN_ID = 9200
NOTICE = (
    "The LightReceipt server saw this prompt while the job ran. "
    "The worker that ran the job read the prompt to answer it. "
    "The disputer received a wrapped copy of the session key. "
    "The chain keeps the hashes."
)


def build_receipt(*, job_id, model_name, model_id, worker, payer, fee_wei,
                  status, ciphertext_hash, response_hash, submit_tx, complete_tx,
                  ciphertext, created_at):
    import base64
    raw = bytes(ciphertext)
    return {
        "format": FORMAT_ID,
        "chainId": CHAIN_ID,
        "jobRegistry": JOB_REGISTRY,
        "jobId": str(job_id),
        "model": {"name": model_name, "id": model_id},
        "worker": worker,
        "payer": payer,
        "fee": {"wei": str(int(fee_wei)), "lcai": str(int(fee_wei) / 10**18)},
        "status": status,
        "ciphertextHash": ciphertext_hash,
        "responseHash": response_hash,
        "tx": {"submit": submit_tx, "complete": complete_tx, "settle": None},
        "ciphertext": {"b64": base64.b64encode(raw).decode(), "bytes": len(raw)},
        "notice": NOTICE,
        "createdAt": created_at,
    }
