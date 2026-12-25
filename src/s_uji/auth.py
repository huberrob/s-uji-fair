"""HTTP Basic authentication for the REST API: user names and passwords come from a config file (text file).

Format: one user per line, `user = password`; lines starting with # are comments:

    # config/user.txt
    demo  = demo
    alice = pbkdf2_sha256$600000$<salt hex>$<hash hex>      (made with: s-uji-api --hash-password)

The password may be plain text (everything after the first `=`, spaces at both ends removed) or a hash.
File: --users FILE, or S_UJI_USERS, else config/user.txt inside the package (delivers the user demo / demo).
Passwords are checked in constant time. HTTP Basic sends the password with every request: use it only over HTTPS."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from collections import defaultdict, deque
from pathlib import Path

DEFAULT_FILE = Path(__file__).parent / "config" / "user.txt"
ITERATIONS = 600_000
MAX_FAILURES, WINDOW = 10, 60.0            # more failed logins than this per client within WINDOW seconds: 429


def hash_password(password: str, iterations: int = ITERATIONS) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), iterations).hex()
    return f"pbkdf2_sha256${iterations}${salt}${digest}"


def check_password(password: str, stored: str) -> bool:
    if stored.startswith("pbkdf2_sha256$"):
        try:
            _, it, salt, digest = stored.split("$")
            test = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(it)).hex()
        except ValueError:
            return False
        return hmac.compare_digest(test, digest)
    return hmac.compare_digest(password.encode(), stored.encode())


def load_users(path=None):
    """(users {name: password or hash}, file). path None: S_UJI_USERS, else config/user.txt of the package."""
    path = str(path or os.environ.get("S_UJI_USERS") or DEFAULT_FILE)
    users = {}
    with open(path, encoding="utf-8-sig") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            name, sep, password = line.partition("=")
            name, password = name.strip(), password.strip()
            if not sep or not name or not password:
                raise ValueError(f"{path}, line {n}: expected 'user = password'")
            users[name] = password
    if not users:
        raise ValueError(f"{path}: no users")
    return users, path


def has_demo_login(users) -> bool:
    return "demo" in users and check_password("demo", users["demo"])


class Throttle:
    """Counts failed logins per client (in memory); blocks a client that fails too often."""

    def __init__(self):
        self.fail = defaultdict(deque)

    def blocked(self, client: str) -> bool:
        q, now = self.fail[client], time.monotonic()
        while q and now - q[0] > WINDOW:
            q.popleft()
        return len(q) >= MAX_FAILURES

    def failed(self, client: str):
        self.fail[client].append(time.monotonic())
