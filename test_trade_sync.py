import os
import sqlite3
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from fastapi import HTTPException
import holdings_sync
import trade_sync


def namu_row(date, code, name, kind, qty, price, after=0.0):
    return {"trd_dt": date, "ral_trd_dt": date, "iem_cd": code, "iem_nm": name, "sps_cd_krl_anm": kind,
            "trd_qty": float(qty), "trd_uit_pr": float(price), "trd_amt": float(qty) * float(price), "trd_af_bnc_qty": after}


def toss_tx(symbol, side, qty, price, time_="2026-11-20T10:00:00+09:00", settled=True, country="KR", cancel=False):
    return {"transactionType": side, "marketCountry": country, "symbol": symbol, "quantity": str(qty),
            "filledPrice": None if price is None else str(price), "amount": str(qty * (price or 1)),
            "settlementDate": "2026-11-24", "settled": settled, "transactionTime": time_ if settled else None,
            "isCancellation": cancel}


class TradeSyncTests(unittest.TestCase):
    def setUp(self):
        trade_sync._last_result = None
        trade_sync._last_synced_at = 0
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = os.path.join(tmp.name, "trades.db")
        with sqlite3.connect(self.db) as conn:
            conn.execute("""CREATE TABLE trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT, stock_code TEXT NOT NULL, stock_name TEXT NOT NULL,
                trade_type TEXT NOT NULL, quantity INTEGER NOT NULL, price INTEGER NOT NULL, amount INTEGER NOT NULL,
                order_no TEXT, account_no TEXT, account_name TEXT, trade_date TEXT NOT NULL, memo TEXT, created_at TEXT NOT NULL)""")
            conn.execute("""CREATE TABLE holdings (
                id INTEGER PRIMARY KEY AUTOINCREMENT, broker TEXT NOT NULL, stock_code TEXT NOT NULL,
                stock_name TEXT NOT NULL, quantity INTEGER NOT NULL, avg_buy_price REAL NOT NULL,
                updated_at TEXT NOT NULL, UNIQUE(broker, stock_code))""")
            conn.execute("INSERT INTO holdings (broker, stock_code, stock_name, quantity, avg_buy_price, updated_at) "
                         "VALUES ('toss', '352820', '하이브', 1, 1, 'x')")
        p = patch.object(holdings_sync, "DB_PATH", self.db)
        p.start()
        self.addCleanup(p.stop)

    def trades(self):
        with sqlite3.connect(self.db) as conn:
            return conn.execute("SELECT stock_code, stock_name, trade_type, quantity, price, trade_date, account_name, order_no "
                                "FROM trades ORDER BY id").fetchall()

    def test_convert_namu_filters_and_normalizes(self):
        rows = trade_sync.convert_namu([
            namu_row("20261120", "Q580039", "KB ETN", "ETN매수", 2, 75000),
            namu_row("20261120", "005930", "삼성전자", "코스피매도", 1, 70000),
            namu_row("20261120", "005930", "삼성전자", "입고", 1, 70000),
            namu_row("20261120", "005930", "삼성전자", "코스피매수", 1.5, 70000),
        ])
        self.assertEqual([(r["stock_code"], r["trade_type"]) for r in rows], [("580039", "매수"), ("005930", "매도")])

    def test_identical_fills_same_day_get_distinct_stable_keys(self):
        raw = [namu_row("20261120", "005930", "삼성전자", "코스피매수", 1, 70000)] * 2
        first, second = trade_sync.convert_namu(raw), trade_sync.convert_namu(raw)
        self.assertNotEqual(first[0]["order_no"], first[1]["order_no"])
        self.assertEqual([r["order_no"] for r in first], [r["order_no"] for r in second])

    def test_convert_toss_skips_cancel_and_overseas(self):
        rows = trade_sync.convert_toss([
            toss_tx("352820", "BUY", 1, 172600),
            toss_tx("352820", "SELL", 1, 180000, cancel=True),
            toss_tx("AAPL", "BUY", 1, 190, country="US"),
        ], {"352820": "하이브"})
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["stock_name"], rows[0]["trade_date"], rows[0]["trade_type"]), ("하이브", "20261120", "매수"))

    def test_unsettled_toss_included_with_average_price(self):
        row = trade_sync.convert_toss([toss_tx("053800", "SELL", 1, None, settled=False)], {})[0]
        self.assertEqual((row["trade_type"], row["price"], row["memo"]), ("매도", 1, trade_sync.UNSETTLED_MEMO))

    def test_settlement_date_converted_to_trade_date(self):
        self.assertEqual(trade_sync.settlement_to_trade_date("20261201"), "20261127")
        self.assertEqual(trade_sync.settlement_to_trade_date("20261130"), "20261126")
        self.assertEqual(trade_sync.settlement_to_trade_date("20261028"), "20261026")
        self.assertEqual(trade_sync.settlement_to_trade_date("20261006"), "20261001")  # 추석 대체휴일 10/5
        row = trade_sync.convert_toss([toss_tx("352820", "SELL", 1, 190000, time_="2026-12-01T09:00:00+09:00")], {})[0]
        self.assertEqual(row["trade_date"], "20261120")  # settlementDate 2026-11-24 기준

    @patch("trade_sync.fetch_toss")
    @patch("trade_sync.fetch_namu")
    def test_sync_inserts_once_and_skips_duplicates_and_manual(self, fetch_namu, fetch_toss):
        with sqlite3.connect(self.db) as conn:
            conn.execute("INSERT INTO trades (stock_code, stock_name, trade_type, quantity, price, amount, trade_date, created_at) "
                         "VALUES ('000660', 'SK하이닉스', '매도', 1, 600000, 600000, '20261120', 'x')")
        fetch_namu.return_value = [namu_row("20261120", "005930", "삼성전자", "코스피매수", 3, 70000),
                                   namu_row("20261120", "000660", "SK하이닉스", "코스피매도", 1, 600000)]
        fetch_toss.return_value = [toss_tx("352820", "BUY", 1, 172600)]
        result = trade_sync.sync_trades()
        self.assertEqual((result["namu"]["inserted"], result["namu"]["skipped"]), (1, 1))
        self.assertEqual(result["toss"]["inserted"], 1)
        again = trade_sync.sync_trades(force=True)
        self.assertEqual((again["namu"]["inserted"], again["toss"]["inserted"]), (0, 0))
        rows = self.trades()
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1][:7], ("005930", "삼성전자", "매수", 3, 70000, "20261120", "나무증권"))
        self.assertEqual(rows[2][1], "하이브")

    @patch("trade_sync.fetch_toss", return_value=[])
    @patch("trade_sync.fetch_namu")
    def test_start_date_uses_last_imported_trade_minus_lookback(self, fetch_namu, fetch_toss):
        with sqlite3.connect(self.db) as conn:
            conn.execute("INSERT INTO trades (stock_code, stock_name, trade_type, quantity, price, amount, order_no, trade_date, created_at) "
                         "VALUES ('005930', 'x', '매수', 1, 1, 1, 'namu:abc', '20261120', 'x')")
        fetch_namu.return_value = []
        trade_sync.sync_trades()
        start, end = fetch_namu.call_args.args
        self.assertEqual(start, "20261113")
        self.assertEqual(len(end), 8)
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(trade_sync.start_date(conn, "toss", datetime(2026, 11, 26)), "20261027")

    @patch("trade_sync.fetch_toss", return_value=[])
    @patch("trade_sync.fetch_namu", side_effect=HTTPException(status_code=502, detail="실패"))
    def test_one_broker_failure_does_not_block_other_and_not_throttled(self, fetch_namu, fetch_toss):
        result = trade_sync.sync_trades()
        self.assertEqual(result["namu"], {"error": "실패"})
        self.assertEqual(result["toss"]["inserted"], 0)
        trade_sync.sync_trades()
        self.assertEqual(fetch_namu.call_count, 2)  # 실패 결과는 쓰로틀 캐시하지 않음

    @patch("trade_sync.fetch_toss", return_value=[])
    @patch("trade_sync.fetch_namu", return_value=[])
    def test_success_is_throttled(self, fetch_namu, fetch_toss):
        trade_sync.sync_trades()
        self.assertTrue(trade_sync.sync_trades()["cached"])
        self.assertEqual(fetch_namu.call_count, 1)


class WatchlistRemovalTests(unittest.TestCase):
    def test_held_stocks_are_removed_from_watchlist(self):
        with tempfile.TemporaryDirectory() as tmp, sqlite3.connect(os.path.join(tmp, "t.db")) as conn:
            conn.execute("CREATE TABLE holdings (broker TEXT, stock_code TEXT)")
            conn.execute("CREATE TABLE watchlist (stock_code TEXT)")
            conn.executemany("INSERT INTO holdings VALUES (?, ?)", [("namuh", "005930"), ("toss", "352820"), ("mirae", "000660")])
            conn.executemany("INSERT INTO watchlist VALUES (?)", [("005930",), ("352820",), ("000660",), ("035420",)])
            self.assertEqual(holdings_sync.remove_held_from_watchlist(conn), 2)
            self.assertEqual(sorted(r[0] for r in conn.execute("SELECT stock_code FROM watchlist")), ["000660", "035420"])


if __name__ == "__main__":
    unittest.main()
