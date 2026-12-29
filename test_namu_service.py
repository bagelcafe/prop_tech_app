import os
import json
import sqlite3
import tempfile
import unittest
from decimal import Decimal
from unittest.mock import Mock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import auth
import holdings_sync
import namu_service
import trade_sync


ACCOUNT = "12345678901"
ENV = {"NAMU_APP_KEY": "key", "NAMU_APP_SECRET": "secret", "NAMU_Account_ID": ACCOUNT}


def response(data, status=200, headers=None):
    return Mock(ok=status < 400, status_code=status, json=Mock(return_value=data), headers=headers or {})


def token_response():
    return response({"access_token": "token", "expires_in": 86400})


def item(code, name, qty, price, tp="현금"):
    return {"iem_cd": code, "iem_nm": name, "tp_cd_nm": tp, "rsdl_qty": qty, "phs_pr": price}


def balance(items, eval_amount=1000, cash=500, buy=900, rsp_cd="00000"):
    return {"Output_0": {"dca": cash, "tot_eal_amt": eval_amount, "tot_byn_amt": buy}, "Output_1": items, "rsp_cd": rsp_cd}


class NamuServiceTests(unittest.TestCase):
    def setUp(self):
        namu_service._token = None
        namu_service._token_expires_at = 0
        namu_service._last_result = None
        namu_service._last_synced_at = 0
        namu_service._last_call_at = 0
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "trades.db")
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""CREATE TABLE holdings (
                id INTEGER PRIMARY KEY AUTOINCREMENT, broker TEXT NOT NULL, stock_code TEXT NOT NULL,
                stock_name TEXT NOT NULL, quantity INTEGER NOT NULL, avg_buy_price REAL NOT NULL,
                updated_at TEXT NOT NULL, UNIQUE(broker, stock_code))""")
            conn.executemany(
                "INSERT INTO holdings (broker, stock_code, stock_name, quantity, avg_buy_price, updated_at) VALUES (?,?,?,?,?,?)",
                [("namuh", "005930", "삼성전자", 1, 100, "old"), ("namuh", "004690", "삼천리", 1, 100, "old"),
                 ("mirae", "005930", "삼성전자", 7, 70000, "old")],
            )
        patches = [patch.object(holdings_sync, "DB_PATH", self.db_path), patch.object(holdings_sync, "DATA_DIR", self.tmp.name),
                   patch.object(namu_service, "CALL_INTERVAL", 0),
                   patch.dict(os.environ, ENV), patch("namu_service.time.sleep")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def holdings(self, broker="namuh"):
        with sqlite3.connect(self.db_path) as conn:
            return {r[0]: (r[1], r[2]) for r in conn.execute(
                "SELECT stock_code, quantity, avg_buy_price FROM holdings WHERE broker = ?", (broker,))}

    @patch("namu_service.requests.post")
    def test_sync_mirrors_holdings_and_keeps_other_brokers(self, post):
        post.side_effect = [token_response(), response(balance([
            item("005930", "삼성전자", "10.000000", 100),
            item("005930", "삼성전자", "30.000000", 200, "유통융자"),
            item("Q580039", "KB 레버리지 ETN", "2.000000", "175289"),
            item("388720", "유일로보틱스", "0.000000", 60798),
        ]))]
        result = namu_service.sync_holdings()
        self.assertEqual(self.holdings(), {"005930": (40, 175.0), "580039": (2, 175289.0)})
        self.assertEqual(self.holdings("mirae"), {"005930": (7, 70000.0)})
        self.assertEqual((result["added"], result["updated"], result["removed"]), (1, 1, 1))
        self.assertEqual((result["item_count"], result["cash_amount"], result["eval_amount"]), (2, 500, 1000))
        self.assertNotIn(ACCOUNT, str(result))
        self.assertEqual(post.call_args.kwargs["json"]["Input_0"]["act_no"], ACCOUNT)
        self.assertEqual(namu_service.get_sync_state()["item_count"], 2)

    @patch("namu_service.requests.post")
    def test_continuation_pages_are_merged(self, post):
        post.side_effect = [
            token_response(),
            response(balance([item("005930", "삼성전자", 1, 100)], rsp_cd="00218"), headers={"cts_flag": "Y", "cts": "NEXT"}),
            response(balance([item("000660", "SK하이닉스", 2, 200)], rsp_cd="00166"), headers={"cts_flag": "N"}),
        ]
        namu_service.sync_holdings()
        self.assertEqual(set(self.holdings()), {"005930", "000660"})
        self.assertEqual(post.call_args.kwargs["headers"]["cts"], "NEXT")
        self.assertEqual(post.call_args.kwargs["headers"]["cts_flag"], "Y")

    @patch("namu_service.requests.post")
    def test_failed_continuation_page_leaves_db_unchanged(self, post):
        before = self.holdings()
        post.side_effect = [
            token_response(),
            response(balance([item("005930", "삼성전자", 1, 100)]), headers={"cts_flag": "Y", "cts": "NEXT"}),
            response({}, 500),
        ]
        with self.assertRaises(HTTPException) as ctx:
            namu_service.sync_holdings()
        self.assertEqual(ctx.exception.status_code, 502)
        self.assertEqual(self.holdings(), before)
        self.assertTrue(namu_service.get_sync_state()["last_error"])

    @patch("namu_service.requests.post")
    def test_rsp_cd_error_with_http_200_is_rejected(self, post):
        before = self.holdings()
        post.side_effect = [token_response(), response({"rsp_cd": "11165", "rsp_msg": "계좌번호를 잘못 입력하셨습니다."})]
        with self.assertRaises(HTTPException) as ctx:
            namu_service.sync_holdings()
        self.assertEqual(ctx.exception.status_code, 502)
        self.assertEqual(self.holdings(), before)

    @patch("namu_service.requests.post")
    def test_execution_error_logs_date_and_safe_message_hints(self, post):
        post.side_effect = [
            token_response(),
            response({"rsp_cd": "11512", "rsp_msg": f"조회일 영업일 아님 {ACCOUNT} 개인이름 token", "extra": "secret"}),
        ]
        body = {"Input_0": {"orr_dt": "20261229", "act_no": ACCOUNT}}
        with self.assertLogs("namu", level="WARNING") as logs, self.assertRaises(HTTPException) as ctx:
            namu_service.call_namu(namu_service.EXECUTION_PATH, body)
        output = " ".join(logs.output)
        self.assertIn("주문일=20261229 HTTP=200 rsp_cd=11512", output)
        self.assertIn("영업일", output)
        self.assertIn("조회일", output)
        for secret in (ACCOUNT, "개인이름", "token", "secret"):
            self.assertNotIn(secret, output)
        self.assertEqual(ctx.exception.detail, "나무증권 조회에 실패했습니다. (코드 11512)")

    @patch("namu_service.requests.post")
    def test_execution_failure_rejects_untrusted_diagnostic_fields(self, post):
        post.side_effect = [token_response(), response({"rsp_cd": ACCOUNT, "rsp_msg": ACCOUNT})]
        body = {"Input_0": {"orr_dt": ACCOUNT, "act_no": ACCOUNT}}
        with self.assertLogs("namu", level="WARNING") as logs, self.assertRaises(HTTPException) as ctx:
            namu_service.call_namu(namu_service.EXECUTION_PATH, body)
        self.assertIn("주문일=invalid HTTP=200 rsp_cd=invalid 메시지단서=없음", logs.output[0])
        self.assertNotIn(ACCOUNT, " ".join(logs.output))
        self.assertNotIn(ACCOUNT, ctx.exception.detail)

    @patch("namu_service.requests.post")
    def test_execution_http_error_logs_date_without_body(self, post):
        post.side_effect = [token_response(), response({"rsp_msg": ACCOUNT}, status=500)]
        with self.assertLogs("namu", level="WARNING") as logs, self.assertRaises(HTTPException):
            namu_service.call_namu(namu_service.EXECUTION_PATH, {"Input_0": {"orr_dt": "20261224", "act_no": ACCOUNT}})
        self.assertIn("주문일=20261224 HTTP=500", logs.output[0])
        self.assertNotIn(ACCOUNT, " ".join(logs.output))

    @patch("namu_service.requests.post")
    def test_execution_diagnostic_identifies_failed_day_after_success(self, post):
        post.side_effect = [
            token_response(),
            response({"rsp_cd": "00000", "Output_0": []}),
            response({"rsp_cd": "11512", "rsp_msg": "조회일이 영업일이 아닙니다."}),
        ]
        with self.assertLogs("namu", level="WARNING") as logs, self.assertRaises(HTTPException):
            trade_sync.fetch_namu_executions(["20261229", "20261228", "20261224"])
        self.assertIn("주문일=20261228 HTTP=200 rsp_cd=11512", logs.output[0])
        self.assertEqual(post.call_count, 3)

    def test_invalid_items_are_rejected(self):
        for bad in (item("00593", "짧은코드", 1, 100), item("005930", "삼성전자", -1, 100),
                    item("005930", "삼성전자", "1.5", 100), item("005930", "삼성전자", 1, "NaN"),
                    item("005930", "", 1, 100), item("005930", "삼성전자", 1, 0)):
            with self.assertRaises(ValueError, msg=bad):
                namu_service.aggregate_items([bad])

    def test_zero_qty_row_with_blank_code_is_skipped(self):
        # 실측(2026-12): 잔고수량 0·미결제수량만 남은 행이 종목코드·종목명 빈 값으로 온다.
        blank = {"iem_cd": "", "iem_nm": "", "rsdl_qty": "0.0", "phs_pr": "0", "ny_stl_qty": "3"}
        items = namu_service.aggregate_items([item("005930", "삼성전자", 1, 100), blank])
        self.assertEqual([i["stock_code"] for i in items], ["005930"])
        with self.assertRaises(ValueError):
            namu_service.aggregate_items([dict(blank, rsdl_qty="1")])
        with self.assertRaises(ValueError):
            namu_service.aggregate_items([dict(blank, rsdl_qty="abc")])

    @patch("namu_service.requests.post")
    def test_blank_zero_qty_row_does_not_fail_sync(self, post):
        blank = {"iem_cd": "", "iem_nm": "", "rsdl_qty": "0.0", "phs_pr": "0"}
        post.side_effect = [token_response(), response(balance([item("005930", "삼성전자", 2, 100), blank]))]
        namu_service.sync_holdings()
        self.assertEqual(self.holdings()["005930"][0], 2)

    @patch("namu_service.requests.post")
    def test_invalid_item_leaves_db_unchanged(self, post):
        before = self.holdings()
        post.side_effect = [token_response(), response(balance([item("005930", "삼성전자", "abc", 100)]))]
        with self.assertRaises(HTTPException):
            namu_service.sync_holdings()
        self.assertEqual(self.holdings(), before)

    @patch("namu_service.requests.post")
    def test_empty_result_with_nonzero_eval_does_not_wipe(self, post):
        before = self.holdings()
        post.side_effect = [token_response(), response(balance([], eval_amount=12345))]
        with self.assertRaises(HTTPException):
            namu_service.sync_holdings()
        self.assertEqual(self.holdings(), before)

    @patch("namu_service.requests.post")
    def test_empty_result_with_zero_eval_clears_namuh(self, post):
        post.side_effect = [token_response(), response(balance([], eval_amount=0))]
        self.assertEqual(namu_service.sync_holdings()["removed"], 2)
        self.assertEqual(self.holdings(), {})
        self.assertEqual(len(self.holdings("mirae")), 1)

    @patch("namu_service.requests.post")
    def test_sync_is_throttled_and_token_reused(self, post):
        post.side_effect = [token_response(), response(balance([item("005930", "삼성전자", 1, 100)])),
                            response(balance([item("005930", "삼성전자", 1, 100)]))]
        self.assertFalse(namu_service.sync_holdings()["cached"])
        self.assertTrue(namu_service.sync_holdings()["cached"])
        self.assertEqual(post.call_count, 2)
        namu_service.sync_holdings(force=True)
        self.assertEqual(post.call_count, 3)  # 토큰 재발급 없이 잔고만 재조회

    @patch("namu_service.requests.post")
    def test_rate_limit_is_retried(self, post):
        post.side_effect = [token_response(), response({"rsp_cd": "IGW42902"}, 429),
                            response(balance([item("005930", "삼성전자", 3, 100)]))]
        namu_service.sync_holdings()
        self.assertEqual(self.holdings()["005930"], (3, 100.0))

    @patch("namu_service.requests.post")
    def test_revoked_token_is_replaced_once(self, post):
        post.side_effect = [token_response(), response({}, 401),
                            response({"access_token": "new", "expires_in": 86400}),
                            response(balance([item("005930", "삼성전자", 1, 100)]))]
        namu_service.sync_holdings()
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer new")

    @patch("namu_service.requests.post")
    def test_invalidated_token_400_igw40043_is_replaced_once(self, post):
        post.side_effect = [token_response(), response({"rsp_cd": "IGW40043", "rsp_msg": "유효하지 않은 token 입니다."}, 400),
                            response({"access_token": "new", "expires_in": 86400}),
                            response(balance([item("005930", "삼성전자", 1, 100)]))]
        namu_service.sync_holdings()
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer new")
        self.assertEqual(self.holdings()["005930"], (1, 100.0))

    @patch("namu_service.requests.post")
    def test_other_400_is_not_retried(self, post):
        post.side_effect = [token_response(), response({"rsp_cd": "IGW40000"}, 400)]
        with self.assertRaises(HTTPException):
            namu_service.sync_holdings()
        self.assertEqual(post.call_count, 2)

    @patch("namu_service.requests.post")
    def test_missing_account_returns_503_without_calls(self, post):
        with patch.dict(os.environ, {"NAMU_Account_ID": ""}):
            with self.assertRaises(HTTPException) as ctx:
                namu_service.sync_holdings()
        self.assertEqual(ctx.exception.status_code, 503)
        post.assert_not_called()

    @patch("namu_service.requests.post")
    def test_missing_credentials_returns_503(self, post):
        with patch.dict(os.environ, {"NAMU_APP_KEY": ""}):
            with self.assertRaises(HTTPException) as ctx:
                namu_service.sync_holdings()
        self.assertEqual(ctx.exception.status_code, 503)
        post.assert_not_called()

    def test_weighted_average_rounding(self):
        items = namu_service.aggregate_items([item("005930", "삼성전자", 1, 100), item("005930", "삼성전자", 2, 101)])
        self.assertEqual(items[0]["avg_buy_price"], Decimal("100.67"))

    @patch("namu_service.call_namu")
    def test_fetch_current_price(self, call):
        call.return_value = ({"Output_0": {"stck_prpr": "75200"}, "rsp_cd": "00000"}, {})
        self.assertEqual(namu_service.fetch_current_price("005930"), 75200)
        call.assert_called_once_with(
            "/krstock/quote/v1/currentPrice",
            {"Input_0": {"iem_cd": "005930", "market_cd": "KRX"}},
        )

    @patch("namu_service.call_namu")
    def test_invalid_current_price_is_rejected(self, call):
        for payload in ({"Output_0": {}}, {"Output_0": {"stck_prpr": "0"}},
                        {"Output_0": {"stck_prpr": "12.5"}}, {"Output_0": []}):
            with self.subTest(payload=payload):
                call.return_value = (payload, {})
                with self.assertRaises(HTTPException) as ctx:
                    namu_service.fetch_current_price("005930")
                self.assertEqual(ctx.exception.status_code, 502)

        with self.assertRaises(ValueError):
            namu_service.fetch_current_price("123")

    @patch("namu_service.requests.post")
    def test_token_history_records_issuance_not_cache_hits(self, post):
        post.side_effect = [token_response(), response({"access_token": "new", "expires_in": 86400})]
        self.assertEqual(namu_service.get_token(), "token")
        self.assertEqual(namu_service.get_token(), "token")
        self.assertEqual(namu_service.get_token(previous_token="token"), "new")
        with open(os.path.join(self.tmp.name, "namu_token_history.json"), encoding="utf-8") as file:
            history = json.load(file)
        self.assertEqual([item["reason"] for item in history], ["initial", "invalidated"])
        self.assertTrue(all(item["ip"] is None and item["issued_at"] for item in history))
        self.assertTrue(all(item["origin"] == "127.0.0.1" for item in history))
        self.assertNotIn("token", json.dumps(history))
        self.assertEqual(post.call_count, 2)

    @patch("namu_service.requests.post", return_value=token_response())
    def test_existing_history_without_origin_is_preserved(self, post):
        path = os.path.join(self.tmp.name, "namu_token_history.json")
        previous = {"issued_at": "2026-12-11 15:50:33", "reason": "initial", "ip": None}
        with open(path, "w", encoding="utf-8") as file:
            json.dump([previous], file)
        namu_service.get_token()
        with open(path, encoding="utf-8") as file:
            history = json.load(file)
        self.assertEqual(history[0], previous)
        self.assertEqual(history[1]["origin"], "127.0.0.1")

    @patch("namu_service.requests.post", return_value=token_response())
    def test_expired_token_recorded_and_failed_issue_not_recorded(self, post):
        namu_service.get_token()
        namu_service._token_expires_at = 0
        namu_service.get_token()
        post.return_value = response({}, 500)
        namu_service._token_expires_at = 0
        with self.assertRaises(HTTPException):
            namu_service.get_token()
        with open(os.path.join(self.tmp.name, "namu_token_history.json"), encoding="utf-8") as file:
            self.assertEqual([item["reason"] for item in json.load(file)], ["initial", "expired"])

    @patch("namu_service.requests.post", return_value=token_response())
    def test_corrupt_history_is_not_overwritten_and_token_remains_cached(self, post):
        path = os.path.join(self.tmp.name, "namu_token_history.json")
        with open(path, "w", encoding="utf-8") as file:
            file.write("{broken")
        with self.assertLogs("namu", level="ERROR"):
            with self.assertRaises(HTTPException) as ctx:
                namu_service.get_token()
        self.assertEqual(ctx.exception.status_code, 500)
        with open(path, encoding="utf-8") as file:
            self.assertEqual(file.read(), "{broken")
        self.assertEqual(namu_service.get_token(), "token")
        self.assertEqual(post.call_count, 1)

    @patch("namu_service.requests.post", return_value=token_response())
    def test_history_endpoint_is_protected_and_does_not_issue_token(self, post):
        app = FastAPI()
        app.include_router(auth.router)
        app.include_router(namu_service.router)
        app.add_middleware(auth.AuthMiddleware)
        with patch.dict(os.environ, {"APP_PASSWORD": "test-password", "APP_SESSION_SECRET": "test-secret"}):
            client = TestClient(app)
            self.assertEqual(client.get("/api/namu/token-history").status_code, 401)
            self.assertEqual(client.post("/api/auth/login", json={"password": "test-password"}).status_code, 200)
            self.assertEqual(client.get("/api/namu/token-history").json(), {"items": []})
            post.assert_not_called()
            namu_service.get_token()
            result = client.get("/api/namu/token-history")
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.headers["cache-control"], "no-store")
            self.assertEqual(result.json()["items"][0]["reason"], "initial")


if __name__ == "__main__":
    unittest.main()
