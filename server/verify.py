"""Offline receipt check. Chain reads are injected so tests do not touch a network."""
import base64

from eth_hash.auto import keccak

from .receipt import FORMAT_ID, NOTICE


def _hex(value):
    text = str(value).lower()
    return text if text.startswith("0x") else "0x" + text


def check_receipt(receipt, chain):
    """Return MATCH, NO MATCH, or FLAG. chain is a dict of the chain's JobCompleted fields."""
    reasons = []
    if not isinstance(receipt, dict):
        return {"result": "FLAG", "reasons": ["receipt is not an object"]}
    if receipt.get("format") != FORMAT_ID:
        reasons.append("format id")
    if receipt.get("notice") != NOTICE:
        reasons.append("notice")
    if reasons:
        return {"result": "FLAG", "reasons": reasons}
    try:
        raw = base64.b64decode(receipt["ciphertext"]["b64"], validate=True)
    except Exception:
        return {"result": "NO MATCH", "reasons": ["ciphertext"]}
    digest = "0x" + keccak(raw).hex()
    file_hash = _hex(receipt.get("ciphertextHash"))
    chain_hash = _hex(chain.get("ciphertextHash"))
    if digest != file_hash or digest != chain_hash:
        reasons.append("ciphertext hash")
    if _hex(receipt.get("worker")) != _hex(chain.get("worker")):
        reasons.append("worker")
    if int(receipt.get("chainId") or 0) != int(chain.get("chainId") or 0):
        reasons.append("chain id")
    if reasons:
        return {"result": "NO MATCH", "reasons": reasons}
    return {"result": "MATCH", "reasons": []}
