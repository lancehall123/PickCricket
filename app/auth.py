"""User accounts: passwords, sessions, CSRF protection and login throttling.

Sessions are signed cookies (Starlette's SessionMiddleware) holding only the
user id and a CSRF token. Every state-changing request from the browser must
carry that CSRF token, as a form field or an X-CSRF-Token header.
"""
from __future__ import annotations

import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User

_hasher = PasswordHasher()

USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,30}$")
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 200

# A hash of a random password, checked when the username does not exist, so
# that a login takes as long whether or not the account exists.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


class AccountError(ValueError):
    """A sign-up or login problem. The message is safe to show users."""


# --- Passwords and users ----------------------------------------------------

def hash_password(password: str) -> str:
    return _hasher.hash(password)


def check_password_rules(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AccountError(f"Passwords need at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise AccountError("That password is too long.")


def normalise_username(username: str) -> str:
    return (username or "").strip().lower()


def create_user(db: Session, username: str, password: str, display_name: str | None = None,
                is_admin: bool = False) -> User:
    username = normalise_username(username)
    if not USERNAME_RE.match(username):
        raise AccountError("Usernames are 3-30 characters: letters, numbers, dots, dashes or underscores.")
    check_password_rules(password)
    if db.query(User).filter_by(username=username).first():
        raise AccountError("That username is taken.")
    display_name = (display_name or "").strip()[:50] or username
    user = User(username=username, display_name=display_name,
                password_hash=hash_password(password), is_admin=is_admin)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def authenticate(db: Session, username: str, password: str) -> User | None:
    user = db.query(User).filter_by(username=normalise_username(username)).first()
    if user is None:
        try:
            _hasher.verify(_DUMMY_HASH, password or "")
        except VerificationError:
            pass
        return None
    try:
        _hasher.verify(user.password_hash, password or "")
    except (VerificationError, InvalidHashError):
        return None
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
        db.commit()
    return user


def set_password(db: Session, user: User, password: str) -> None:
    check_password_rules(password)
    user.password_hash = hash_password(password)
    db.commit()


def signup_code_ok(code: str | None) -> bool:
    """If SIGNUP_CODE is set, new accounts must give it."""
    expected = os.environ.get("SIGNUP_CODE", "")
    if not expected:
        return True
    return secrets.compare_digest((code or "").strip(), expected)


# --- Login throttling -------------------------------------------------------

class LoginThrottle:
    """Allow at most `limit` failed logins per key within `window` seconds.

    Kept in memory, which suits a single-machine deployment.
    """

    def __init__(self, limit: int = 5, window: float = 15 * 60):
        self.limit = limit
        self.window = window
        self._failures: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def _trim(self, key: str, now: float) -> deque:
        q = self._failures[key]
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def blocked(self, *keys: str) -> bool:
        now = time.monotonic()
        with self._lock:
            return any(len(self._trim(k, now)) >= self.limit for k in keys)

    def fail(self, *keys: str) -> None:
        now = time.monotonic()
        with self._lock:
            for k in keys:
                self._trim(k, now).append(now)

    def clear(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._failures.pop(k, None)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()


login_throttle = LoginThrottle()


# --- Sessions ---------------------------------------------------------------

def log_in(request: Request, user: User) -> None:
    request.session.clear()   # new session on login: no fixation
    request.session["user_id"] = user.id
    request.session["csrf"] = secrets.token_urlsafe(32)


def log_out(request: Request) -> None:
    request.session.clear()


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


def check_csrf(request: Request, submitted: str | None) -> None:
    expected = request.session.get("csrf")
    if not expected or not submitted or not secrets.compare_digest(submitted, expected):
        raise HTTPException(status_code=403, detail="Your session has expired. Reload the page and try again.")


def current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    user_id = request.session.get("user_id")
    if user_id is None:
        return None
    user = db.get(User, user_id)
    if user is None:
        request.session.clear()
    return user


def require_user(request: Request, user: User | None = Depends(current_user)) -> User:
    """For JSON endpoints that change things: signed in, with a valid CSRF header."""
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in first.")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        check_csrf(request, request.headers.get("x-csrf-token"))
    return user
