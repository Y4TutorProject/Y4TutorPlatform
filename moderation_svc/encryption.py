import base64
import binascii
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class ContentCipher:
    """Encrypts the reported message copy with AES-256-GCM, like messaging_svc/encrypt.py."""

    def __init__(self, key_b64):
        try:
            key = base64.b64decode(key_b64 or "", validate=True)
        except (binascii.Error, ValueError):
            key = b""
        if len(key) != 32:
            raise RuntimeError("Set MODERATION_KEY to a base64-encoded 32-byte key.")
        self.aes = AESGCM(key)

    def encrypt(self, content: dict) -> str:
        nonce = os.urandom(12)  # new random nonce for every report
        ciphertext = self.aes.encrypt(nonce, json.dumps(content).encode("utf-8"), None)
        return base64.b64encode(nonce + ciphertext).decode("ascii")

    def decrypt(self, blob: str):
        """Return the content, or None if it was altered or the key is wrong."""
        try:
            raw = base64.b64decode(blob)
            return json.loads(self.aes.decrypt(raw[:12], raw[12:], None))
        except (InvalidTag, ValueError, binascii.Error):
            return None
