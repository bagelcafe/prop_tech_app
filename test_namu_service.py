import os
import sqlite3
import tempfile
import unittest
from decimal import Decimal
from unittest.mock import Mock, patch

from fastapi import HTTPException
import holdings_sync
import namu_service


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
        patches = [patch.object(holdings_sync, "DB_PATH", self.db_path), patch.object(namu_service, "CALL_INTERVAL", 0),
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

    def test_invalid_items_are_rejected(self):
        for bad in (item("00593", "짧은코드", 1, 100), item("005930", "삼성전자", -1, 100),
                    item("005930", "삼성전자", "1.5", 100), item("005930", "삼성전자", 1, "NaN"),
                    item("005930", "", 1, 100), item("005930", "삼성전자", 1, 0)):
            with self.assertRaises(ValueError, msg=bad):
                namu_service.aggregate_items([bad])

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


if __name__ == "__main__":
    unittest.main()
