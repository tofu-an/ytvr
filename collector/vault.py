#!/usr/bin/env python3
"""Password encryption for the feed's data files.

The repository is public, so everything personal (the feed, tracked channels,
queries, block lists) is stored encrypted. The same password is typed into the
feed page, which decrypts in the browser.

Format: base64( "SF1" | salt[16] | nonce[12] | AES-256-GCM(zlib(json)) ),
key = PBKDF2-HMAC-SHA256(password, salt, 250000 iterations).

Command line, with FEED_PASSWORD set:
    python collector/vault.py show private.json.enc        # print decrypted JSON
    python collector/vault.py write private.json.enc < new.json
"""
import base64
import hashlib
import json
import os
import sys
import zlib
from pathlib import Path

MAGIC = b"SF1"
ITERATIONS = 250_000
_keys = {}
_salt = None


def password():
    pw = os.environ.get("FEED_PASSWORD", "").strip()
    if not pw:
        sys.exit("FEED_PASSWORD is not set. Add it in Settings > Secrets > Actions.")
    return pw


def _key(pw, salt):
    if (pw, salt) not in _keys:
        _keys[(pw, salt)] = hashlib.pbkdf2_hmac(
            "sha256", pw.encode("utf-8"), salt, ITERATIONS, 32
        )
    return _keys[(pw, salt)]


def _aes(pw, salt):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return AESGCM(_key(pw, salt))


def decrypt(text, pw):
    global _salt
    raw = base64.b64decode(text)
    if raw[:3] != MAGIC:
        raise ValueError("not an encrypted feed file")
    salt, nonce, body = raw[3:19], raw[19:31], raw[31:]
    plain = zlib.decompress(_aes(pw, salt).decrypt(nonce, body, None))
    _salt = _salt or salt  # keep one salt, so the key is derived once per run
    return json.loads(plain.decode("utf-8"))


def encrypt(obj, pw):
    global _salt
    _salt = _salt or os.urandom(16)
    nonce = os.urandom(12)
    plain = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    body = _aes(pw, _salt).encrypt(nonce, zlib.compress(plain, 9), None)
    return base64.b64encode(MAGIC + _salt + nonce + body).decode("ascii")


def load(path, default, pw):
    """Missing file gives the default. A file that will not decrypt stops the
    run, so a wrong password can never overwrite real data with an empty feed."""
    path = Path(path)
    if not path.exists():
        return default
    try:
        return decrypt(path.read_text(encoding="ascii"), pw)
    except Exception:
        sys.exit(f"cannot decrypt {path.name}: wrong FEED_PASSWORD or damaged file")


def save(path, obj, pw):
    Path(path).write_text(encrypt(obj, pw) + "\n", encoding="ascii")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("show", "write"):
        sys.exit(__doc__)
    if sys.argv[1] == "show":
        data = load(sys.argv[2], None, password())
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        save(sys.argv[2], json.load(sys.stdin), password())
