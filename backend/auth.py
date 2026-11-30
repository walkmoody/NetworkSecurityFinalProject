"""Local single-account authentication: first-run setup, password check, and login sessions.

The first person to open the web app creates the only account. Its password is never
stored: local_auth/credentials.json (git-ignored, owner-only permissions) keeps a salted
scrypt hash. Everything here uses the Python standard library and runs on this machine;
nothing is sent over the network.

To delete the account (and the knowledge base), run `python -m backend.reset` in a terminal.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
AUTH_DIR = BASE_DIR / "local_auth"
CREDENTIALS_NAME = "credentials.json"

# scrypt is memory-hard, which makes GPU/ASIC guessing expensive. These are OWASP's
# recommended parameters (N=2^17, r=8, p=1: 128 MiB and roughly 0.3 s per hash). The
# parameters are saved with each hash, so they can be raised later without breaking logins.
SCRYPT_PARAMS = {"n": 2**17, "r": 8, "p": 1}
HASH_BYTES = 64
SALT_BYTES = 16

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
PASSWORD_MIN, PASSWORD_MAX = 12, 128
COMMON_PASSWORDS = {
    "password1234", "password12345", "password123456", "123456789012", "1234567890123",
    "qwertyuiop12", "qwerty123456", "iloveyou1234", "letmein12345", "welcome12345",
    "adminadmin12", "administrator", "changeme1234", "passwordpassword", "networksecurity",
}

# Sessions end after 30 idle minutes or 8 hours, whichever comes first.
IDLE_TIMEOUT = 30 * 60
ABSOLUTE_TIMEOUT = 8 * 60 * 60
MAX_SESSIONS = 50

# After 5 wrong passwords in a row, logins are locked: 30 s, then doubling up to 15 min.
FREE_FAILURES = 5
BASE_LOCKOUT = 30
MAX_LOCKOUT = 15 * 60


class AuthError(Exception):
    """A user-safe message about why setup or login was refused."""


class AccountExists(AuthError):
    pass


class LockedOut(AuthError):
    def __init__(self, retry_after: int):
        super().__init__(f"Too many failed sign-in attempts. Try again in {retry_after} seconds.")
        self.retry_after = retry_after


def credentials_file() -> Path:
    return AUTH_DIR / CREDENTIALS_NAME


def _normalize(password: str) -> str:
    # NIST SP 800-63B: normalize Unicode so the same password always hashes the same way.
    return unicodedata.normalize("NFKC", password)


def _hash(password: str, salt: bytes, params: dict[str, int]) -> bytes:
    n, r, p = params["n"], params["r"], params["p"]
    return hashlib.scrypt(_normalize(password).encode("utf-8"), salt=salt, n=n, r=r, p=p,
                          maxmem=256 * n * r * p + 1024 * 1024, dklen=HASH_BYTES)


def validate_username(username: str) -> str:
    if not isinstance(username, str) or not USERNAME_RE.fullmatch(username):
        raise AuthError("Username must be 3-32 characters: letters, numbers, '.', '_' or '-'.")
    return username


def validate_password(password: str, username: str) -> None:
    if not isinstance(password, str):
        raise AuthError("Password is required.")
    normalized = _normalize(password)
    if not PASSWORD_MIN <= len(normalized) <= PASSWORD_MAX:
        raise AuthError(f"Password must be {PASSWORD_MIN}-{PASSWORD_MAX} characters long.")
    lowered = normalized.lower()
    if username.lower() in lowered:
        raise AuthError("Password must not contain the username.")
    if lowered in COMMON_PASSWORDS or len(set(normalized)) < 5:
        raise AuthError("That password is too common or too simple; choose a less predictable one.")


def load_credentials() -> dict[str, Any] | None:
    """The stored account, or None when no account exists or the file is unreadable/invalid."""
    try:
        record = json.loads(credentials_file().read_text(encoding="utf-8"))
        params = record["scrypt"]
        if not (isinstance(record["username"], str) and isinstance(record["account_id"], str)
                and all(isinstance(params[k], int) for k in ("n", "r", "p"))):
            return None
        record["salt_bytes"] = bytes.fromhex(record["salt"])
        record["hash_bytes"] = bytes.fromhex(record["hash"])
        return record
    except (OSError, ValueError, KeyError, TypeError):
        return None


def is_configured() -> bool:
    """True once an account file exists, even a damaged one, so setup can't overwrite it."""
    return credentials_file().exists()


def create_account(username: str, password: str) -> dict[str, Any]:
    """Create the only account. Fails if one exists, so a second visitor can't take over."""
    if is_configured():
        raise AccountExists("An account already exists. Sign in instead.")
    validate_username(username)
    validate_password(password, username)
    salt = secrets.token_bytes(SALT_BYTES)
    params = dict(SCRYPT_PARAMS)
    record = {
        "version": 1,
        "username": username,
        # Sessions remember this ID, so they stop working once the account is reset.
        "account_id": secrets.token_hex(16),
        "kdf": "scrypt",
        "scrypt": params,
        "salt": salt.hex(),
        "hash": _hash(password, salt, params).hex(),
        "created_at": int(time.time()),
    }
    AUTH_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(AUTH_DIR, 0o700)
    # O_EXCL makes creation atomic: if two setup requests race, only one can create the file.
    try:
        fd = os.open(credentials_file(), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise AccountExists("An account already exists. Sign in instead.") from None
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    return load_credentials()


# Checked against when no account exists, so a wrong username costs as much time as a wrong password.
_DUMMY_SALT = secrets.token_bytes(SALT_BYTES)


def check_password(password: str, record: dict[str, Any] | None) -> bool:
    """Constant-time comparison of a password with the stored hash."""
    if not isinstance(password, str) or len(password) > PASSWORD_MAX * 4:
        return False
    if record is None:
        _hash(password, _DUMMY_SALT, SCRYPT_PARAMS)
        return False
    return hmac.compare_digest(_hash(password, record["salt_bytes"], record["scrypt"]),
                               record["hash_bytes"])


def verify_login(username: str, password: str) -> dict[str, Any] | None:
    """The account when both username and password match, otherwise None (no hint which was wrong)."""
    record = load_credentials()
    password_ok = check_password(password, record)
    username_ok = (record is not None and isinstance(username, str)
                   and hmac.compare_digest(username.encode("utf-8"), record["username"].encode("utf-8")))
    return record if password_ok and username_ok else None


class LoginThrottle:
    """Locks logins after repeated failures. One local account, so the counter is global."""

    def __init__(self):
        self.failures = 0
        self.locked_until = 0.0
        self.lock = Lock()

    def check(self) -> None:
        remaining = self.locked_until - time.monotonic()
        if remaining > 0:
            raise LockedOut(int(remaining) + 1)

    def failed(self) -> None:
        self.failures += 1
        if self.failures >= FREE_FAILURES:
            delay = min(BASE_LOCKOUT * 2 ** (self.failures - FREE_FAILURES), MAX_LOCKOUT)
            self.locked_until = time.monotonic() + delay

    def succeeded(self) -> None:
        self.failures = 0
        self.locked_until = 0.0


@dataclass
class Session:
    username: str
    account_id: str
    created: float = field(default_factory=time.monotonic)
    last_seen: float = field(default_factory=time.monotonic)
    # Per-session state owned by backend.app (the quiz attempt store).
    state: dict[str, Any] = field(default_factory=dict)


class SessionStore:
    """Server-side sessions keyed by a random 256-bit token. The cookie holds only the token."""

    def __init__(self):
        self._sessions: dict[str, Session] = {}
        self._lock = Lock()

    def create(self, record: dict[str, Any]) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._expire()
            if len(self._sessions) >= MAX_SESSIONS:
                oldest = min(self._sessions, key=lambda t: self._sessions[t].last_seen)
                del self._sessions[oldest]
            self._sessions[token] = Session(record["username"], record["account_id"])
        return token

    def get(self, token: str | None) -> Session | None:
        if not token:
            return None
        record = load_credentials()
        with self._lock:
            session = self._sessions.get(token)
            if session is None:
                return None
            now = time.monotonic()
            if (record is None or not hmac.compare_digest(session.account_id, record["account_id"])
                    or now - session.last_seen > IDLE_TIMEOUT or now - session.created > ABSOLUTE_TIMEOUT):
                del self._sessions[token]
                return None
            session.last_seen = now
            return session

    def delete(self, token: str | None) -> None:
        with self._lock:
            self._sessions.pop(token or "", None)

    def clear(self) -> None:
        with self._lock:
            self._sessions.clear()

    def _expire(self) -> None:
        now = time.monotonic()
        for token, s in list(self._sessions.items()):
            if now - s.last_seen > IDLE_TIMEOUT or now - s.created > ABSOLUTE_TIMEOUT:
                del self._sessions[token]
