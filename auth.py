"""단일 관리자 인증 — 비밀번호 로그인 + HMAC 서명 세션 쿠키.

보안 원칙
- 기본 차단(deny-by-default): `/api/*`, `/kiwoom/*` 는 PUBLIC_PATHS 에 명시된 경로를 빼고 모두 인증 필요.
  새 라우터를 추가해도 자동으로 보호된다.
- fail-closed: `APP_PASSWORD` 가 설정되지 않으면 보호 경로는 503 으로 잠긴다.
- HTTP 와 WebSocket 모두 검사하는 순수 ASGI 미들웨어(`@app.middleware("http")` 는 WebSocket 을 거치지 않음).
- CSRF: 쿠키는 SameSite=Strict, 추가로 상태 변경 요청·WebSocket 의 Origin 이 Host 와 다르면 403.

환경변수(요청 시점에 읽음 — main.py 가 .env 를 늦게 로드해도 반영됨)
- APP_PASSWORD           관리자 비밀번호(필수, 12자 이상 권장)
- APP_SESSION_SECRET     세션 서명 키(선택). 없으면 프로세스 기동 시 난수 → 재시작 시 재로그인.
- APP_SESSION_TTL_HOURS  세션 유효시간(기본 12)
- APP_COOKIE_SECURE      1 이면 쿠키 Secure + HSTS(HTTPS 뒤에서만 켤 것)
- APP_ALLOWED_ORIGINS    Host 와 다른 허용 Origin(쉼표 구분, 예: https://example.com)
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

logger = logging.getLogger("auth")

COOKIE_NAME = "pt_session"

# 인증 없이 접근 가능한 경로(정확히 일치). 부동산 실거래가 조회는 공개 서비스.
PUBLIC_PATHS = frozenset({
    "/api/config",
    "/api/regions",
    "/api/search",
    "/api/visitors",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/status",
    "/kiwoom/conditions",  # React SPA 화면(HTML). 데이터 API 는 /kiwoom/api/* 로 보호됨.
})
PROTECTED_PREFIXES = ("/api/", "/kiwoom/")

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# 로그인 실패 제한: IP 별 WINDOW 초 안에 MAX_FAILURES 회 실패하면 잠금.
LOGIN_MAX_FAILURES = 5
LOGIN_WINDOW_SEC = 15 * 60

_process_secret = secrets.token_bytes(32)
_fail_lock = threading.Lock()
_failures: Dict[str, List[float]] = {}


# ── 설정 ────────────────────────────────────────────────────────────────
def _password() -> str:
    return os.environ.get("APP_PASSWORD", "")


def _secret() -> bytes:
    configured = os.environ.get("APP_SESSION_SECRET", "")
    return configured.encode("utf-8") if configured else _process_secret


def _ttl_sec() -> int:
    try:
        hours = float(os.environ.get("APP_SESSION_TTL_HOURS", "12"))
    except ValueError:
        hours = 12.0
    return int(max(0.1, min(hours, 24 * 30)) * 3600)


def cookie_secure() -> bool:
    return os.environ.get("APP_COOKIE_SECURE", "0").strip().lower() in ("1", "true", "yes")


def docs_enabled() -> bool:
    return os.environ.get("ENABLE_API_DOCS", "0").strip().lower() in ("1", "true", "yes")


def is_configured() -> bool:
    return bool(_password())


# ── 세션 토큰(무상태) ─────────────────────────────────────────────────────
def _password_fingerprint() -> str:
    # 비밀번호를 바꾸면 기존 세션이 모두 무효화되도록 서명에 포함(원문은 담지 않음).
    return hashlib.sha256(_password().encode("utf-8")).hexdigest()


def _sign(payload: bytes) -> str:
    mac = hmac.new(_secret(), payload + b"|" + _password_fingerprint().encode(), hashlib.sha256)
    return base64.urlsafe_b64encode(mac.digest()).decode().rstrip("=")


def issue_token(now: Optional[float] = None) -> str:
    now = time.time() if now is None else now
    payload = json.dumps({"exp": int(now) + _ttl_sec(), "n": secrets.token_hex(8)}, separators=(",", ":")).encode()
    body = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    return f"{body}.{_sign(payload)}"


def verify_token(token: Optional[str], now: Optional[float] = None) -> bool:
    if not token or not is_configured() or len(token) > 512 or "." not in token:
        return False
    body, sig = token.rsplit(".", 1)
    try:
        payload = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        data = json.loads(payload)
        exp = int(data["exp"])
    except Exception:
        return False
    if not hmac.compare_digest(sig, _sign(payload)):
        return False
    now = time.time() if now is None else now
    return now < exp


# ── 경로 분류 ────────────────────────────────────────────────────────────
def is_protected(path: str) -> bool:
    if path in PUBLIC_PATHS:
        return False
    return path.startswith(PROTECTED_PREFIXES)


def _header(scope, name: bytes) -> Optional[str]:
    for key, value in scope.get("headers", []):
        if key == name:
            return value.decode("latin-1")
    return None


def _cookie(scope, name: str) -> Optional[str]:
    raw = _header(scope, b"cookie")
    if not raw:
        return None
    for part in raw.split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value
    return None


def _origin_allowed(scope) -> bool:
    origin = _header(scope, b"origin")
    if origin is None:
        return True  # 브라우저가 아닌 클라이언트(curl 등)는 쿠키 자체가 없으면 어차피 거부됨
    host = _header(scope, b"host") or ""
    netloc = urlsplit(origin).netloc
    if netloc and netloc == host:
        return True
    extra = [o.strip().rstrip("/") for o in os.environ.get("APP_ALLOWED_ORIGINS", "").split(",") if o.strip()]
    return origin.rstrip("/") in extra


# ── 로그인 실패 제한 ─────────────────────────────────────────────────────
def _recent_failures(ip: str, now: float) -> List[float]:
    items = [t for t in _failures.get(ip, []) if now - t < LOGIN_WINDOW_SEC]
    if items:
        _failures[ip] = items
    else:
        _failures.pop(ip, None)
    return items


def login_locked(ip: str, now: Optional[float] = None) -> bool:
    now = time.time() if now is None else now
    with _fail_lock:
        return len(_recent_failures(ip, now)) >= LOGIN_MAX_FAILURES


def record_failure(ip: str, now: Optional[float] = None) -> None:
    now = time.time() if now is None else now
    with _fail_lock:
        _recent_failures(ip, now)
        _failures.setdefault(ip, []).append(now)


def reset_failures(ip: Optional[str] = None) -> None:
    with _fail_lock:
        if ip is None:
            _failures.clear()
        else:
            _failures.pop(ip, None)


# ── ASGI 미들웨어 ────────────────────────────────────────────────────────
_SECURITY_HEADERS: Tuple[Tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"same-origin"),
)


class AuthMiddleware:
    """보호 경로의 HTTP/WebSocket 요청을 세션 쿠키로 검사하고 보안 헤더를 붙인다."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        kind = scope.get("type")
        if kind not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        protected = is_protected(path)

        if protected:
            status, detail = self._check(scope, kind)
            if status:
                if kind == "websocket":
                    # 핸드셰이크 전에 close → 클라이언트에는 403 으로 거부됨
                    await send({"type": "websocket.close", "code": 1008})
                    return
                await self._reject(send, status, detail)
                return

        if kind == "websocket":
            await self.app(scope, receive, send)
            return

        secure = cookie_secure()

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"server"]
                existing = {k.lower() for k, _ in headers}
                for key, value in _SECURITY_HEADERS:
                    if key not in existing:
                        headers.append((key, value))
                if protected and b"cache-control" not in existing:
                    headers.append((b"cache-control", b"no-store"))
                if secure:
                    headers.append((b"strict-transport-security", b"max-age=31536000"))
                message = dict(message, headers=headers)
            await send(message)

        await self.app(scope, receive, send_with_headers)

    @staticmethod
    def _check(scope, kind: str) -> Tuple[int, str]:
        if not is_configured():
            return 503, "서버에 APP_PASSWORD 가 설정되지 않아 개인 API 가 잠겨 있습니다."
        if (kind == "websocket" or scope.get("method") in UNSAFE_METHODS) and not _origin_allowed(scope):
            return 403, "허용되지 않은 Origin 입니다."
        if not verify_token(_cookie(scope, COOKIE_NAME)):
            return 401, "로그인이 필요합니다."
        return 0, ""

    @staticmethod
    async def _reject(send, status: int, detail: str) -> None:
        body = json.dumps({"detail": detail}, ensure_ascii=False).encode("utf-8")
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(body)).encode()),
                (b"cache-control", b"no-store"),
                *_SECURITY_HEADERS,
            ],
        })
        await send({"type": "http.response.body", "body": body})


# ── 로그인 API ──────────────────────────────────────────────────────────
router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    password: str


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/status")
def auth_status(request: Request):
    return {
        "configured": is_configured(),
        "authenticated": verify_token(request.cookies.get(COOKIE_NAME)),
    }


@router.post("/login")
def auth_login(payload: LoginRequest, request: Request, response: Response):
    if not is_configured():
        raise HTTPException(status_code=503, detail="서버에 APP_PASSWORD 가 설정되지 않았습니다.")
    scope = request.scope
    if not _origin_allowed(scope):
        raise HTTPException(status_code=403, detail="허용되지 않은 Origin 입니다.")
    ip = _client_ip(request)
    if login_locked(ip):
        raise HTTPException(status_code=429, detail="로그인 시도가 너무 많습니다. 잠시 후 다시 시도하세요.")
    supplied = payload.password.encode("utf-8")[:1024]
    if not hmac.compare_digest(supplied, _password().encode("utf-8")):
        record_failure(ip)
        logger.warning("로그인 실패 ip=%s", ip)
        raise HTTPException(status_code=401, detail="비밀번호가 올바르지 않습니다.")
    reset_failures(ip)
    logger.info("로그인 성공 ip=%s", ip)
    response.set_cookie(
        COOKIE_NAME,
        issue_token(),
        max_age=_ttl_sec(),
        httponly=True,
        secure=cookie_secure(),
        samesite="strict",
        path="/",
    )
    return {"authenticated": True}


@router.post("/logout")
def auth_logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, secure=cookie_secure(), samesite="strict")
    return {"authenticated": False}
