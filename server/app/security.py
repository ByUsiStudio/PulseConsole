from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from typing import Dict, List, Optional

try:
    import bcrypt
except Exception:  # pragma: no cover
    bcrypt = None  # type: ignore[assignment]

_PBKDF2_ROUNDS = 260_000


def hash_password(password: str) -> str:
    if bcrypt is not None:
        return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("ascii")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ROUNDS)
    return "pbkdf2${}${}${}".format(_PBKDF2_ROUNDS, salt.hex(), dk.hex())


def verify_password(password: str, stored: str) -> bool:
    if not stored:
        return False
    if stored.startswith("pbkdf2$"):
        try:
            _, rounds, salt_hex, hash_hex = stored.split("$")
            dk = hashlib.pbkdf2_hmac(
                "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(rounds)
            )
            return hmac.compare_digest(dk.hex(), hash_hex)
        except Exception:
            return False
    if bcrypt is not None:
        try:
            return bcrypt.checkpw(password.encode("utf-8"), stored.encode("ascii"))
        except Exception:
            return False
    return False


def token_hash(token: str) -> str:
    """设备令牌只存 SHA-256，泄露数据库也拿不到可用凭证。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


class SessionStore:
    def __init__(self, ttl_minutes: int = 720):
        self.ttl = max(1, int(ttl_minutes)) * 60
        self._items: Dict[str, float] = {}
        self._lock = threading.RLock()

    def create(self) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._prune()
            self._items[token] = time.time() + self.ttl
        return token

    def validate(self, token: Optional[str]) -> bool:
        if not token:
            return False
        with self._lock:
            exp = self._items.get(token)
            if exp is None:
                return False
            if exp < time.time():
                self._items.pop(token, None)
                return False
            self._items[token] = time.time() + self.ttl
            return True

    def revoke(self, token: Optional[str]) -> None:
        if token:
            with self._lock:
                self._items.pop(token, None)

    def _prune(self) -> None:
        now = time.time()
        for key in [k for k, v in self._items.items() if v < now]:
            self._items.pop(key, None)


class RateLimiter:
    def __init__(self, max_failures: int = 6, window_seconds: int = 600):
        self.max_failures = max_failures
        self.window = window_seconds
        self._failures: Dict[str, List[float]] = {}
        self._lock = threading.RLock()

    def blocked(self, ip: str) -> bool:
        return len(self._recent(ip)) >= self.max_failures

    def retry_after(self, ip: str) -> int:
        recent = self._recent(ip)
        if len(recent) < self.max_failures:
            return 0
        return max(1, int(self.window - (time.time() - recent[0])))

    def fail(self, ip: str) -> None:
        with self._lock:
            self._recent(ip, mutate=True)
            self._failures.setdefault(ip, []).append(time.time())

    def reset(self, ip: str) -> None:
        with self._lock:
            self._failures.pop(ip, None)

    def _recent(self, ip: str, mutate: bool = False) -> List[float]:
        now = time.time()
        with self._lock:
            items = [t for t in self._failures.get(ip, []) if now - t < self.window]
            if mutate or items != self._failures.get(ip):
                if items:
                    self._failures[ip] = items
                else:
                    self._failures.pop(ip, None)
            return items
