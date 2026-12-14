"""Access checks for admin actions."""
import os
import secrets

from fastapi import Depends, HTTPException, Request

from app.auth import check_csrf, current_user
from app.models import User


def admin_token_ok(token: str | None) -> bool:
    expected = os.environ.get("ADMIN_TOKEN", "")
    return bool(expected and token and secrets.compare_digest(token, expected))


def require_admin(request: Request, user: User | None = Depends(current_user)) -> None:
    """Allow scripts with a valid X-Admin-Token header (needs ADMIN_TOKEN set),
    or a signed-in admin user sending the session's CSRF token."""
    if admin_token_ok(request.headers.get("x-admin-token")):
        return
    if user is not None and user.is_admin:
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            check_csrf(request, request.headers.get("x-csrf-token"))
        return
    raise HTTPException(status_code=403, detail="Admins only.")
