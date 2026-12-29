"""120선 추세 스크리너(일봉 + 30분봉) 단위 테스트 — 실 API/실 DB 미사용."""
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

import kiwoom_fastapi.main as kiwoom


def _make_daily_bars(prices, start_ymd=20260101):
    """과거→최근 prices를 키움 ka10081 형식(최신→과거)으로 변환."""
    bars = []
    for i, p in enumerate(prices):
        bars.append({"dt": f"{start_ymd + i}", "cur_prc": str(p)})
    bars.reverse()
    return bars


def _make_30m_bars(prices, base_ymd=20261201):
    """과거→최근 prices를 키움 ka10080 형식(최신→과거)으로 변환."""
    bars = []
    for i, p in enumerate(prices):
        day = base_ymd + (i // 13)
        slot = i % 13
        hh = 9 + (slot * 30) // 60
        mm = (slot * 30) % 60
        bars.append({"cntr_tm": f"{day}{hh:02d}{mm:02d}00", "cur_prc": str(p)})
    bars.reverse()
    return bars


class EvaluateMa120Tests(unittest.TestCase):
    def test_both_above_ma120_matches(self):
        # 119개 100원 + 최신 220원 -> MA120 = (119*100 + 220)/120 = 101원
        daily = _make_daily_bars([100] * 119 + [220])
        min30 = _make_30m_bars([200] * 119 + [320])
        res = kiwoom.evaluate_above_ma120(daily, min30, period=120)
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["matched"])
        self.assertEqual(res["ma120_1d"], 101)
        self.assertEqual(res["ma120_30m"], 201)
        self.assertGreater(res["gap_1d_pct"], 100)
        self.assertGreater(res["gap_30m_pct"], 50)

    def test_30m_below_ma120_does_not_match(self):
        daily = _make_daily_bars([100] * 119 + [220])
        min30 = _make_30m_bars([300] * 119 + [180])
        res = kiwoom.evaluate_above_ma120(daily, min30, period=120)
        self.assertEqual(res["status"], "ok")
        self.assertFalse(res["matched"])

    def test_handles_signed_comma_and_unsorted_bars(self):
        daily = list(reversed(_make_daily_bars([100] * 119 + [220])))  # 오래된 순으로 뒤집어도 정렬됨
        daily[0]["cur_prc"] = "+100"
        daily[-1]["cur_prc"] = "-220"
        min30 = _make_30m_bars(["200"] * 119 + ["+320"])
        res = kiwoom.evaluate_above_ma120(daily, min30, period=120)
        self.assertTrue(res["matched"])

    def test_insufficient_bars_returns_insufficient(self):
        daily = _make_daily_bars([100] * 119)
        min30 = _make_30m_bars([100] * 120)
        self.assertEqual(kiwoom.evaluate_above_ma120(daily, min30)["status"], "insufficient")

    def test_below_30m_ma120_evaluates_independently_of_daily(self):
        # 일봉 데이터 부족해도 30분봉 120선 하회 판별 가능
        daily_short = _make_daily_bars([100] * 10)
        min30_below = _make_30m_bars([200] * 119 + [150])
        res = kiwoom.evaluate_below_30m_ma120(daily_short, min30_below, period=120)
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["below_30m"])
        self.assertIsNone(res["ma120_1d"])
        self.assertLess(res["gap_30m_pct"], 0)

        min30_above = _make_30m_bars([200] * 119 + [250])
        res2 = kiwoom.evaluate_below_30m_ma120(daily_short, min30_above, period=120)
        self.assertFalse(res2["below_30m"])


class CollectCandidatesTests(unittest.TestCase):
    def test_merges_holdings_and_watchlist_and_skips_non_6char(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE holdings (id INTEGER PRIMARY KEY, broker TEXT, stock_code TEXT, stock_name TEXT)")
        conn.execute("CREATE TABLE watchlist (id INTEGER PRIMARY KEY, stock_code TEXT, stock_name TEXT, added_at TEXT)")
        conn.execute("INSERT INTO holdings (broker, stock_code, stock_name) VALUES ('toss', '053800', '안랩')")
        conn.execute("INSERT INTO holdings (broker, stock_code, stock_name) VALUES ('namuh', '053800', '안랩')")
        conn.execute("INSERT INTO holdings (broker, stock_code, stock_name) VALUES ('mirae', 'AAPL', '애플')")
        conn.execute("INSERT INTO watchlist (stock_code, stock_name, added_at) VALUES ('053800', '안랩', '2026-12-01')")
        conn.execute("INSERT INTO watchlist (stock_code, stock_name, added_at) VALUES ('005930', '삼성전자', '2026-12-02')")

        cands = {c["stock_code"]: c for c in kiwoom.collect_db_candidates(conn)}
        self.assertEqual(set(cands.keys()), {"053800", "005930"})
        self.assertEqual(cands["053800"]["sources"], ["namuh", "toss", "watchlist"])
        self.assertTrue(cands["053800"]["is_holding"])
        self.assertTrue(cands["053800"]["is_watchlist"])
        self.assertEqual(cands["005930"]["sources"], ["watchlist"])
        self.assertFalse(cands["005930"]["is_holding"])
        conn.close()


class ScreenerEndpointTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.db_path = os.path.join(self.tmpdir.name, "trades.db")
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""CREATE TABLE holdings (
                id INTEGER PRIMARY KEY AUTOINCREMENT, broker TEXT, stock_code TEXT,
                stock_name TEXT, quantity INTEGER, avg_buy_price REAL, updated_at TEXT)""")
            conn.execute("""CREATE TABLE watchlist (
                id INTEGER PRIMARY KEY AUTOINCREMENT, stock_code TEXT, stock_name TEXT, added_at TEXT)""")
            conn.execute("INSERT INTO holdings (broker, stock_code, stock_name, quantity, avg_buy_price, updated_at) VALUES ('toss', '053800', '안랩', 10, 90000, '2026-12-01')")
            conn.execute("INSERT INTO holdings (broker, stock_code, stock_name, quantity, avg_buy_price, updated_at) VALUES ('namuh', '035420', 'NAVER', 5, 200000, '2026-12-01')")
            conn.execute("INSERT INTO watchlist (stock_code, stock_name, added_at) VALUES ('005930', '삼성전자', '2026-12-01')")
            conn.execute("INSERT INTO watchlist (stock_code, stock_name, added_at) VALUES ('000660', 'SK하이닉스', '2026-12-01')")

        kiwoom._ma120_cache["data"] = None
        kiwoom._ma120_cache["timestamp"] = 0.0

    def test_screener_filters_skips_30m_when_daily_below_and_caches(self):
        calls = []

        def fake_post(url, headers=None, json=None):
            api_id = headers["api-id"]
            code = json["stk_cd"]
            calls.append((code, api_id, headers.get("cont-yn")))
            resp = MagicMock()
            resp.status_code = 200
            resp.raise_for_status = MagicMock()
            resp.headers = {}

            if code == "053800":
                # 일봉·30분봉 모두 120선 위 (30분봉은 2페이지 연속조회)
                if api_id == "ka10081":
                    resp.json.return_value = {"return_code": 0, "stk_dt_pole_chart_qry": _make_daily_bars([10000] * 119 + [15000])}
                elif headers.get("cont-yn") != "Y":
                    resp.headers = {"cont-yn": "Y", "next-key": "PAGE2"}
                    resp.json.return_value = {"return_code": 0, "stk_min_pole_chart_qry": _make_30m_bars([10000] * 60 + [15000], base_ymd=20261205)}
                else:
                    resp.json.return_value = {"return_code": 0, "stk_min_pole_chart_qry": _make_30m_bars([10000] * 60, base_ymd=20261120)}
            elif code == "035420":
                # 보유종목: 일봉도 120선 아래지만, 보유종목이므로 30분봉까지 조회해 holdings_below_30m 에 포함
                if api_id == "ka10081":
                    resp.json.return_value = {"return_code": 0, "stk_dt_pole_chart_qry": _make_daily_bars([210000] * 119 + [180000])}
                else:
                    resp.json.return_value = {"return_code": 0, "stk_min_pole_chart_qry": _make_30m_bars([200000] * 119 + [180000])}
            elif code == "005930":
                # 비보유(관심전용): 일봉부터 120선 아래 -> ka10080 호출 생략되어야 함
                resp.json.return_value = {"return_code": 0, "stk_dt_pole_chart_qry": _make_daily_bars([70000] * 119 + [50000])}
            elif code == "000660":
                # 비보유(관심전용): 일봉 위, 30분봉 아래 -> 상회·보유하회 모두 제외
                if api_id == "ka10081":
                    resp.json.return_value = {"return_code": 0, "stk_dt_pole_chart_qry": _make_daily_bars([100000] * 119 + [150000])}
                else:
                    resp.json.return_value = {"return_code": 0, "stk_min_pole_chart_qry": _make_30m_bars([160000] * 119 + [140000])}
            return resp

        with patch.object(kiwoom, "DB_PATH", self.db_path), \
             patch.object(kiwoom, "get_access_token", new=AsyncMock(return_value="tok")), \
             patch.object(kiwoom.asyncio, "sleep", new=AsyncMock()), \
             patch.object(kiwoom.httpx.AsyncClient, "post", side_effect=fake_post):
            client = TestClient(kiwoom.app)
            r1 = client.get("/api/screener/above-ma120")
            self.assertEqual(r1.status_code, 200)
            body = r1.json()
            self.assertFalse(body["cached"])
            self.assertEqual(body["total_candidates"], 4)
            self.assertEqual(body["evaluated_count"], 4)
            self.assertEqual(len(body["items"]), 1)
            self.assertEqual(body["items"][0]["stock_code"], "053800")
            self.assertEqual(body["items"][0]["cur_prc"], 15000)

            # 보유종목 중 30분봉 120선 하회: 035420 만 포함 (053800은 상회, 000660은 비보유)
            self.assertEqual(body["holding_candidates"], 2)
            self.assertEqual(body["holding_evaluated_count"], 2)
            self.assertEqual([x["stock_code"] for x in body["holdings_below_30m"]], ["035420"])
            self.assertLess(body["holdings_below_30m"][0]["gap_30m_pct"], 0)

            # 비보유 005930 은 일봉에서 탈락해 ka10080 을 호출하지 않았어야 함
            self.assertNotIn(("005930", "ka10080", None), calls)
            # 보유 035420 은 일봉 아래여도 30분봉을 호출했어야 함
            self.assertIn(("035420", "ka10080", None), calls)
            # 053800 은 연속조회로 2페이지 호출됨
            self.assertIn(("053800", "ka10080", "Y"), calls)

            # 2회차 호출은 캐시 히트 (추가 API 호출 없음)
            prev_calls = len(calls)
            r2 = client.get("/api/screener/above-ma120")
            self.assertEqual(r2.status_code, 200)
            self.assertTrue(r2.json()["cached"])
            self.assertEqual(len(calls), prev_calls)

            # refresh=true 는 캐시 무시
            r3 = client.get("/api/screener/above-ma120?refresh=true")
            self.assertEqual(r3.status_code, 200)
            self.assertFalse(r3.json()["cached"])
            self.assertGreater(len(calls), prev_calls)


if __name__ == "__main__":
    unittest.main()
