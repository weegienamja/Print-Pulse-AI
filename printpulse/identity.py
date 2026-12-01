"""One local owner, multiple independently revocable sessions."""
import os
from pathlib import Path
import hashlib
import hmac
import secrets
import sqlite3
import time
from contextlib import contextmanager
from http.cookies import SimpleCookie, CookieError

from fastapi import HTTPException

SESSION_DAYS = 30
COOKIE = "pp_session"

@contextmanager
def database(home):
    db = sqlite3.connect(home / "telemetry.sqlite3", timeout=8)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()

def verifier(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, maxmem=128*1024**2)

def cookie_value(header):
    try:
        cookies = SimpleCookie()
        cookies.load(header)
        item = cookies.get(COOKIE)
        return item.value if item and len(item.value) <= 80 else ""
    except (CookieError, ValueError):
        return ""

def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()

def signed_in(home, token):
    if not token:
        return False
    with database(home) as db:
        return bool(db.execute("SELECT 1 FROM sessions WHERE digest=? AND expires>?", (digest(token),time.time())).fetchone())

def username(home):
    with database(home) as db:
        row = db.execute("SELECT username FROM owner WHERE id=1").fetchone()
        return row[0] if row else None

def sign_in(home, user, password, create):
    with database(home) as db:
        if create:
            salt = secrets.token_bytes(16)
            try:
                db.execute("INSERT INTO owner VALUES(1,?,?,?)", (user,salt,verifier(password,salt)))
            except sqlite3.IntegrityError:
                raise HTTPException(409, "An owner already exists. Sign in with that account.")
        else:
            row = db.execute("SELECT * FROM owner WHERE id=1").fetchone()
            candidate = verifier(password, row["salt"] if row else bytes(16))
            if not row or not hmac.compare_digest(row["verifier"],candidate) or user.casefold()!=row["username"].casefold():
                raise HTTPException(401,"The username or password is incorrect.")
        token = secrets.token_urlsafe(32)
        db.execute("DELETE FROM sessions WHERE expires<=?",(time.time(),))
        db.execute("INSERT INTO sessions VALUES(?,?)",(digest(token),time.time()+86400*SESSION_DAYS))
        return token

def protect(value):
    if os.name != "nt":
        from cryptography.fernet import Fernet
        key=(Path(os.environ["CREDENTIALS_DIRECTORY"])/"provider-key").read_bytes().strip()
        return Fernet(key).encrypt(value)
    import win32crypt
    return win32crypt.CryptProtectData(value, "PrintPulse AI", None, None, None, 1)

def unprotect(value):
    if os.name != "nt":
        from cryptography.fernet import Fernet
        key=(Path(os.environ["CREDENTIALS_DIRECTORY"])/"provider-key").read_bytes().strip()
        return Fernet(key).decrypt(value)
    import win32crypt
    return win32crypt.CryptUnprotectData(value, None, None, None, 1)[1]
