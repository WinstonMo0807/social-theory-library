"""Opt-in password proof for existing reader accounts only."""
import base64
import hashlib
import hmac
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.contrib.auth.hashers import Argon2PasswordHasher, PBKDF2PasswordHasher
from django.db.models import Q

from accounts.ownership import normalize_email_identity
from .continuity import require


def _b64(data):
    return base64.b64encode(data).decode("ascii")


def reader_login(user, config):
    if (user.pk not in config.get("password_actors", []) or user.is_staff or user.is_superuser
            or user.role != "reader" or not user.has_usable_password()
            or not user.password.startswith(("pbkdf2_sha256$", "argon2$argon2id$"))):
        return None
    key = base64.b64decode(config["login_key"], validate=True)
    require(len(key)==32 and key != base64.b64decode(config["record_key"],validate=True))
    # Use Django's existing full iteration count. Never copy the Django password field.
    if user.password.startswith("argon2$"):
        hashed = Argon2PasswordHasher().decode(user.password)
        if (hashed["version"], hashed["memory_cost"], hashed["parallelism"], hashed["time_cost"]) != (19,102400,8,2):
            return None
        count, kdf = 2, "argon2id"
    else:
        hashed = PBKDF2PasswordHasher().decode(user.password)
        count, kdf = hashed["iterations"], "pbkdf2"
        if not 600_000 <= count <= 5_000_000:
            return None
    salt = hashed["salt"].encode()
    salted = base64.b64decode(hashed["hash"] + "=" * (-len(hashed["hash"]) % 4), validate=True)
    require(len(salted)==32)
    stored = hashlib.sha256(hmac.digest(salted,b"Client Key","sha256")).digest()
    server = hmac.digest(salted,b"Server Key","sha256")
    aliases = []
    candidates = [(user.email, Q(email__iexact=user.email))]
    if "@" not in user.username:
        candidates.append((user.username,Q(username__iexact=user.username)))
    for name, lookup in candidates:
        if name and not type(user).objects.filter(lookup).exclude(pk=user.pk).exists():
            aliases.append(hashlib.sha256(normalize_email_identity(name).encode()).hexdigest())
    if not aliases:
        return None
    return dict(aliases=aliases, salt=_b64(salt), kdf=kdf, iterations=count, verifier=stored+server, key=key)


def login_stamp(login):
    return hmac.digest(login["key"], login["verifier"]+login["salt"].encode()+
        str(login["iterations"]).encode()+"".join(login["aliases"]).encode(), "sha256").hex()


def seal_login(login, actor, policy):
    iv = os.urandom(12)
    blob = AESGCM(login["key"]).encrypt(iv,login["verifier"],f"stl.login.v1/{actor}/{policy}".encode())
    return dict(aliases=login["aliases"],salt=login["salt"],iterations=login["iterations"],kdf=login["kdf"],sealed=_b64(iv+blob))
