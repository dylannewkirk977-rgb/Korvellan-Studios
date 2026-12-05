"""Login for the web app: one password, signed session cookies.

- The password is stored only as a salted PBKDF2 hash in paths.auth_file
  (console/data/auth.json by default; gitignored; on the server: its data pool).
- Set it with:  uv run korvellan-web --set-password   (typed in the terminal, never logged)
- A successful login gets a signed cookie valid for SESSION_DAYS.
- Too many wrong passwords from one address locks that address out for a while.
"""
import base64
import getpass
import hashlib
import hmac
import json
import secrets
import time
from pathlib import Path

SESSION_DAYS = 90
COOKIE = "korvellan_session"
PBKDF2_ROUNDS = 600_000
MAX_FAILS, LOCK_SECONDS = 5, 300

_fails: dict[str, list[float]] = {}  # ip -> recent failure times


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def load(path: Path) -> dict | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def set_password(path: Path) -> None:
    """Prompt for a new password in the terminal and save its hash."""
    print("Set the password for the Korvellan Studios web app.")
    while True:
        pw = getpass.getpass("New password (at least 10 characters): ")
        if len(pw) < 10:
            print("Too short.")
            continue
        if getpass.getpass("Type it again: ") != pw:
            print("They didn't match. Try again.")
            continue
        break
    salt = secrets.token_bytes(16)
    data = load(path) or {}
    data.update({
        "salt": _b64(salt),
        "hash": _b64(hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, PBKDF2_ROUNDS)),
        "rounds": PBKDF2_ROUNDS,
        # A new secret signs cookies, so changing the password logs every device out.
        "secret": _b64(secrets.token_bytes(32)),
    })
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"Saved. Every device will need to log in again.")


def check_password(data: dict, pw: str) -> bool:
    got = hashlib.pbkdf2_hmac("sha256", pw.encode(), _unb64(data["salt"]), int(data["rounds"]))
    return hmac.compare_digest(got, _unb64(data["hash"]))


def locked_out(ip: str) -> bool:
    now = time.time()
    recent = [t for t in _fails.get(ip, []) if now - t < LOCK_SECONDS]
    _fails[ip] = recent
    return len(recent) >= MAX_FAILS


def record_failure(ip: str) -> None:
    _fails.setdefault(ip, []).append(time.time())


def make_session(data: dict) -> str:
    expires = int(time.time()) + SESSION_DAYS * 86400
    payload = str(expires)
    sig = hmac.new(_unb64(data["secret"]), payload.encode(), hashlib.sha256).digest()
    return f"{payload}.{_b64(sig)}"


def valid_session(data: dict, token: str | None) -> bool:
    if not token or "." not in token:
        return False
    payload, sig = token.rsplit(".", 1)
    want = hmac.new(_unb64(data["secret"]), payload.encode(), hashlib.sha256).digest()
    try:
        ok = hmac.compare_digest(want, _unb64(sig))
    except Exception:
        return False
    return ok and payload.isdigit() and int(payload) > time.time()
