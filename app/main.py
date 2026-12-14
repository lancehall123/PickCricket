import logging
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.exception_handlers import http_exception_handler  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402
from starlette.middleware.sessions import SessionMiddleware  # noqa: E402

from app import pages  # noqa: E402
from app.database import init_db  # noqa: E402
from app.routers import api  # noqa: E402

log = logging.getLogger("pickcricket")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


def _secret_key() -> str:
    key = os.environ.get("SECRET_KEY", "")
    if not key:
        log.warning("SECRET_KEY is not set: using a random one, so everyone is signed out on restart.")
        key = secrets.token_urlsafe(32)
    return key


# Cookies are sent only over HTTPS unless COOKIE_SECURE=false (for local http).
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "true").lower() != "false"

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; object-src 'none'; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}

app = FastAPI(title="PickCricket", lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=_secret_key(),
    session_cookie="pickcricket_session",
    max_age=30 * 24 * 3600,
    same_site="lax",
    https_only=COOKIE_SECURE,
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if request.url.path == "/docs" or request.url.path.startswith("/docs/"):
        # The API docs page loads its scripts from a CDN.
        del response.headers["Content-Security-Policy"]
    return response


@app.exception_handler(StarletteHTTPException)
async def friendly_errors(request: Request, exc: StarletteHTTPException):
    """JSON errors for the API, a simple page for everything else."""
    if request.url.path.startswith("/api") or exc.status_code < 400:
        return await http_exception_handler(request, exc)
    response = pages.render(request, "error.html", None, status=exc.status_code,
                            message=exc.detail if isinstance(exc.detail, str) else "Something went wrong.")
    response.status_code = exc.status_code
    return response


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"ok": True}


app.include_router(api.router)
app.include_router(api.admin)
app.include_router(pages.router)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
