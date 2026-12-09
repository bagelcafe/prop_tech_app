"""auth.py 단위 테스트 — 실서버·실 API 미사용."""
import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import auth

PASSWORD = "correct-horse-battery-staple"


def build_app() -> FastAPI:
    app = FastAPI()
    app.include_router(auth.router)

    @app.get("/api/config")
    def config():
        return {"ok": True}

    @app.get("/api/toss/holdings")
    def holdings():
        return {"items": ["secret"]}

    @app.post("/api/bot/halt")
    def halt():
        return {"halted": True}

    @app.get("/kiwoom/api/holdings")
    def kiwoom_holdings():
        return {"items": []}

    @app.websocket("/api/toss/ws/trades/{market}/{symbol}")
    async def ws(websocket: WebSocket, market: str, symbol: str):
        await websocket.accept()
        await websocket.send_json({"ok": True})
        await websocket.close()

    @app.get("/{full_path:path}")
    def spa(full_path: str):
        return {"spa": full_path}

    app.add_middleware(auth.AuthMiddleware)
    return app


class AuthTestBase(unittest.TestCase):
    env = {"APP_PASSWORD": PASSWORD, "APP_COOKIE_SECURE": "0"}

    def setUp(self):
        patcher = patch.dict(os.environ, self.env, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in ("APP_SESSION_SECRET", "APP_ALLOWED_ORIGINS", "ENABLE_API_DOCS"):
            os.environ.pop(key, None)
        auth.reset_failures()
        self.client = TestClient(build_app(), base_url="http://testserver")

    def login(self, password=PASSWORD):
        return self.client.post("/api/auth/login", json={"password": password})


class TokenTests(AuthTestBase):
    def test_roundtrip(self):
        self.assertTrue(auth.verify_token(auth.issue_token()))

    def test_expired(self):
        token = auth.issue_token(now=1000)
        self.assertFalse(auth.verify_token(token, now=1000 + 13 * 3600))

    def test_tampered(self):
        token = auth.issue_token()
        body, sig = token.rsplit(".", 1)
        self.assertFalse(auth.verify_token(body + "." + sig[:-2] + "AA"))
        self.assertFalse(auth.verify_token("garbage"))
        self.assertFalse(auth.verify_token(""))
        self.assertFalse(auth.verify_token(None))

    def test_password_change_invalidates(self):
        token = auth.issue_token()
        os.environ["APP_PASSWORD"] = "another-password-value"
        self.assertFalse(auth.verify_token(token))

    def test_path_classification(self):
        self.assertFalse(auth.is_protected("/api/regions"))
        self.assertFalse(auth.is_protected("/kiwoom/conditions"))
        self.assertFalse(auth.is_protected("/"))
        self.assertFalse(auth.is_protected("/assets/index.js"))
        self.assertTrue(auth.is_protected("/api/stats"))
        self.assertTrue(auth.is_protected("/api/bot/stops"))
        self.assertTrue(auth.is_protected("/api/new-router/anything"))
        self.assertTrue(auth.is_protected("/kiwoom/api/holdings"))
        self.assertTrue(auth.is_protected("/kiwoom/docs"))


class MiddlewareTests(AuthTestBase):
    def test_public_endpoint_open(self):
        res = self.client.get("/api/config")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers["x-content-type-options"], "nosniff")
        self.assertEqual(res.headers["x-frame-options"], "DENY")

    def test_protected_requires_login(self):
        for method, path in (("get", "/api/toss/holdings"), ("post", "/api/bot/halt"), ("get", "/kiwoom/api/holdings")):
            res = getattr(self.client, method)(path)
            self.assertEqual(res.status_code, 401, path)
            self.assertNotIn("secret", res.text)

    def test_login_flow(self):
        self.assertEqual(self.client.get("/api/auth/status").json(), {"configured": True, "authenticated": False})
        res = self.login()
        self.assertEqual(res.status_code, 200)
        cookie = res.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=strict", cookie)
        self.assertNotIn("secure", cookie)
        self.assertTrue(self.client.get("/api/auth/status").json()["authenticated"])
        res = self.client.get("/api/toss/holdings")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers["cache-control"], "no-store")
        self.assertEqual(self.client.post("/api/bot/halt").status_code, 200)

        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.get("/api/toss/holdings").status_code, 401)

    def test_wrong_password_and_lockout(self):
        for _ in range(auth.LOGIN_MAX_FAILURES):
            self.assertEqual(self.login("wrong").status_code, 401)
        # 잠긴 뒤에는 올바른 비밀번호도 거부
        self.assertEqual(self.login().status_code, 429)
        self.assertEqual(self.client.get("/api/toss/holdings").status_code, 401)

    def test_cross_origin_write_rejected(self):
        self.login()
        res = self.client.post("/api/bot/halt", headers={"Origin": "https://evil.example"})
        self.assertEqual(res.status_code, 403)
        res = self.client.post("/api/bot/halt", headers={"Origin": "http://testserver"})
        self.assertEqual(res.status_code, 200)
        os.environ["APP_ALLOWED_ORIGINS"] = "https://evil.example"
        res = self.client.post("/api/bot/halt", headers={"Origin": "https://evil.example"})
        self.assertEqual(res.status_code, 200)

    def test_cross_origin_login_rejected(self):
        res = self.client.post("/api/auth/login", json={"password": PASSWORD}, headers={"Origin": "https://evil.example"})
        self.assertEqual(res.status_code, 403)

    def test_websocket_requires_login(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect("/api/toss/ws/trades/KR/005930") as ws:
                ws.receive_json()
        self.login()
        with self.client.websocket_connect("/api/toss/ws/trades/KR/005930") as ws:
            self.assertEqual(ws.receive_json(), {"ok": True})

    def test_websocket_cross_origin_rejected(self):
        self.login()
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(
                "/api/toss/ws/trades/KR/005930", headers={"Origin": "https://evil.example"}
            ) as ws:
                ws.receive_json()

    def test_forged_cookie_rejected(self):
        self.client.cookies.set(auth.COOKIE_NAME, "eyJleHAiOjk5OTk5OTk5OTl9.forged")
        self.assertEqual(self.client.get("/api/toss/holdings").status_code, 401)


class SecureCookieTests(AuthTestBase):
    env = {"APP_PASSWORD": PASSWORD, "APP_COOKIE_SECURE": "1"}

    def test_secure_cookie_and_hsts(self):
        client = TestClient(build_app(), base_url="https://testserver")
        res = client.post("/api/auth/login", json={"password": PASSWORD})
        self.assertIn("secure", res.headers["set-cookie"].lower())
        self.assertIn("max-age=31536000", client.get("/api/config").headers["strict-transport-security"])


class FailClosedTests(AuthTestBase):
    env = {"APP_PASSWORD": ""}

    def test_locked_without_password(self):
        self.assertEqual(self.client.get("/api/toss/holdings").status_code, 503)
        self.assertEqual(self.login("").status_code, 503)
        self.assertEqual(self.client.get("/api/config").status_code, 200)
        self.assertFalse(self.client.get("/api/auth/status").json()["configured"])


class MainAppWiringTests(unittest.TestCase):
    """실제 main.app 의 모든 라우트가 공개 목록 외에는 보호되는지 확인(lifespan 미실행)."""

    @classmethod
    def setUpClass(cls):
        import main
        cls.app = main.app

    def test_middleware_installed(self):
        self.assertTrue(any(m.cls is auth.AuthMiddleware for m in self.app.user_middleware))

    def test_docs_disabled_by_default(self):
        self.assertIsNone(self.app.docs_url)
        self.assertIsNone(self.app.redoc_url)
        self.assertIsNone(self.app.openapi_url)

    def test_sensitive_routes_protected(self):
        paths = {getattr(r, "path", "") for r in self.app.routes}
        for path in paths:
            if path.startswith("/api/") and path not in auth.PUBLIC_PATHS:
                self.assertTrue(auth.is_protected(path), path)
        for path in ("/api/toss/holdings", "/api/namu/status", "/api/broker-trades/status", "/api/stats", "/api/bot/stops"):
            self.assertIn(path, paths)
            self.assertTrue(auth.is_protected(path), path)
        self.assertTrue(auth.is_protected("/kiwoom/api/assets/summary"))

    def test_spa_and_docs_paths_do_not_leak(self):
        import main
        from unittest.mock import MagicMock
        # 접속 기록 미들웨어가 실제 stats.json·로그 파일에 쓰지 않도록 차단
        with patch.dict(os.environ, {"APP_PASSWORD": PASSWORD}), \
                patch.object(main.stats_service, "record_request"), \
                patch.object(main, "get_today_logger", return_value=MagicMock()):
            client = TestClient(self.app)
            self.assertEqual(client.get("/api/toss/holdings").status_code, 401)
            self.assertEqual(client.post("/api/bot/stops", json={}).status_code, 401)
            self.assertEqual(client.get("/api/stats").status_code, 401)
            res = client.get("/openapi.json")
            self.assertNotIn("/api/bot", res.text)
            visitors = client.get("/api/visitors")
            self.assertEqual(visitors.status_code, 200)
            self.assertEqual(set(visitors.json()), {"today_visitors", "total_visitors"})


if __name__ == "__main__":
    unittest.main()
