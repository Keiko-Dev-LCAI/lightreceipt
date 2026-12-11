"""Prompt encryption for one Lightchain job.

Raw ECDH X coordinate is the AES-256 key. No extra key derivation.
Output of a wrap is ephemPub(65) || nonce(12) || ciphertext || tag(16).
"""
import base64
import secrets

from cryptography.hazmat.primitives.asymmetric.ec import (
    ECDH, SECP256R1, generate_private_key, EllipticCurvePublicNumbers,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def decode_pubkey(value):
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
    else:
        text = str(value).strip()
        if text.startswith(("0x", "0X")):
            raw = bytes.fromhex(text[2:])
        elif len(text) == 130 and all(c in "0123456789abcdefABCDEF" for c in text):
            raw = bytes.fromhex(text)
        else:
            raw = base64.b64decode(text)
    if len(raw) != 65 or raw[0] != 4:
        raise ValueError("expected an uncompressed P-256 public key")
    return raw


def ecdh_wrap(session_key, peer_pub_bytes):
    x = int.from_bytes(peer_pub_bytes[1:33], "big")
    y = int.from_bytes(peer_pub_bytes[33:65], "big")
    peer = EllipticCurvePublicNumbers(x, y, SECP256R1()).public_key()
    ephem = generate_private_key(SECP256R1())
    shared = ephem.exchange(ECDH(), peer)
    nums = ephem.public_key().public_numbers()
    ephem_pub = b"\x04" + nums.x.to_bytes(32, "big") + nums.y.to_bytes(32, "big")
    nonce = secrets.token_bytes(12)
    sealed = AESGCM(shared).encrypt(nonce, session_key, None)
    return ephem_pub + nonce + sealed


def aes_encrypt(key, plaintext):
    nonce = secrets.token_bytes(12)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, None)


def aes_decrypt(key, blob):
    return AESGCM(key).decrypt(blob[:12], blob[12:], None)
