"""증권사 체결내역 → trades(매매이력) 자동 동기화 (나무·토스 국내 주식, 조회 전용).

- 나무: NH 종합거래내역(/common/inquiry/v1/totalTransaction, 매매만) — 날짜가 결제일(T+2)이라 체결일로 환산.
  결제 전 체결은 종합거래내역에 없어 주식일별주문체결조회(/krstock/inquiry/v1/dailyOrderExecution)로
  미결제 임시 건(memo NAMU_UNSETTLED_MEMO)을 적재하고, 결제되면 확정 건으로 대체한다.
- 토스: /api/v1/transactions (BUY, SELL) — 미결제(체결가 없음)·취소 제외
- 중복 방지: order_no = 'namu:<hash>' / 'toss:<hash>' (2026-11-25 1회 적재와 동일한 키 규칙)
- 증분: 증권사별 마지막 적재 거래일 - LOOKBACK_DAYS 부터 오늘까지 재조회 (결제지연·미결제 → 결제 반영)
설계: NAMU_OPENAPI_DESIGN.md §9, §10
"""
import collections
import hashlib
import logging
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Optional

from fastapi import APIRouter, HTTPException, Response

import holdings_sync
from holdings_sync import KST, now_text


logger = logging.getLogger("trade_sync")
router = APIRouter(prefix="/api/broker-trades", tags=["broker-trades"])

BROKERS = {"namu": "나무증권", "toss": "토스증권"}
LOOKBACK_DAYS = 7          # 결제기준 조회·미결제 → 결제 전환을 다시 반영하기 위한 재조회 폭
INITIAL_DAYS = 30          # 적재 이력이 전혀 없을 때 조회 시작
NAMU_CHUNK_DAYS = 365      # NH 종합거래내역 1회 조회 범위
SYNC_THROTTLE = 300        # 마지막 성공 후 이 시간(초) 내 재요청은 직전 결과 반환
MAX_PAGES = 200
CODE_RE = re.compile(r"^[A-Z0-9]{6}$")

_sync_lock = threading.Lock()
_last_result = None
_last_synced_at = 0.0


def _norm_code(code):
    code = str(code or "").strip()
    return code[1:] if len(code) == 7 and code[0].isalpha() else code


# 국내 주식 결제는 T+2 영업일. 휴장일(주말 제외)은 필요 시 추가한다.
# 2023~2025는 나무 매매이력(2023-04~) 결제일 → 체결일 환산용 (명절 전후 표본을 체결조회 API로 검증, 2026-12-19).
KR_MARKET_HOLIDAYS = {
    "20230123", "20230124", "20230301", "20230501", "20230505", "20230529", "20230606", "20230815",
    "20230928", "20230929", "20231002", "20231003", "20231009", "20231225", "20231229",
    "20240101", "20240209", "20240212", "20240301", "20240410", "20240501", "20240506", "20240515",
    "20240606", "20240815", "20240916", "20240917", "20240918", "20241001", "20241003", "20241009",
    "20241225", "20241231",
    "20250101", "20250127", "20250128", "20250129", "20250130", "20250303", "20250501", "20250505",
    "20250506", "20250603", "20250606", "20250815", "20251003", "20251006", "20251007", "20251008",
    "20251009", "20251225", "20251231",
    "20260101", "20260216", "20260217", "20260218", "20260302", "20260501", "20260505", "20260525",
    "20260603", "20260817", "20260924", "20260925", "20260928", "20261005", "20261009", "20261225",
    "20261231", "20270101",
}
SETTLEMENT_LAG_DAYS = 2
UNSETTLED_MEMO = "토스 API (미결제)"
NAMU_UNSETTLED_MEMO = "나무 API (미결제)"
NAMU_DATE_MIGRATION = "namu_trade_date_settlement_to_trade_v1"


def is_business_day(day: datetime) -> bool:
    return day.weekday() < 5 and day.strftime("%Y%m%d") not in KR_MARKET_HOLIDAYS


def settlement_to_trade_date(settlement: str, lag: int = SETTLEMENT_LAG_DAYS) -> str:
    """결제일(YYYYMMDD) → 체결일: 휴장일·주말을 건너뛰며 영업일 lag일 전."""
    day = datetime.strptime(settlement, "%Y%m%d")
    while lag > 0:
        day -= timedelta(days=1)
        if is_business_day(day):
            lag -= 1
    return day.strftime("%Y%m%d")


def trade_to_settlement_date(trade_date: str, lag: int = SETTLEMENT_LAG_DAYS) -> str:
    """체결일(YYYYMMDD) → 결제일: 휴장일·주말을 건너뛰며 영업일 lag일 후."""
    day = datetime.strptime(trade_date, "%Y%m%d")
    while lag > 0:
        day += timedelta(days=1)
        if is_business_day(day):
            lag -= 1
    return day.strftime("%Y%m%d")


def namu_unsettled_days(today: datetime) -> list:
    """결제일이 오늘 이후(오늘 포함)인 영업일 체결일 목록(최신순). 이 날들의 체결은 종합거래내역에 없을 수 있다."""
    days, day = [], today
    for _ in range(15):
        if is_business_day(day):
            text = day.strftime("%Y%m%d")
            if trade_to_settlement_date(text) < today.strftime("%Y%m%d"):
                break
            days.append(text)
        day -= timedelta(days=1)
    return days


def _key(prefix, base, seq):
    return f"{prefix}:" + hashlib.sha1(f"{base}|{seq[base]}".encode()).hexdigest()[:16]


def convert_namu(rows):
    """NH 종합거래내역 행 → trades 행. 같은 날 동일 체결(base)은 조회 순번으로 구분한다.

    종합거래내역의 trd_dt·ral_trd_dt·rgs_dt는 모두 결제일(T+2)이다(실측, 체결조회 API와 대조) → 체결일로 환산.
    중복 방지 키(base)는 기존 적재분과 같도록 원본 결제일 기준을 유지한다.
    """
    seq, out = collections.Counter(), []
    for r in rows:
        if not isinstance(r, dict):
            continue
        kind = str(r.get("sps_cd_krl_anm") or "")
        side = "매수" if kind.endswith("매수") else "매도" if kind.endswith("매도") else None
        code, name = _norm_code(r.get("iem_cd")), str(r.get("iem_nm") or "").strip()
        date = str(r.get("ral_trd_dt") or r.get("trd_dt") or "")
        try:
            qty, price, amount = float(r["trd_qty"]), float(r["trd_uit_pr"]), float(r["trd_amt"])
        except (KeyError, TypeError, ValueError):
            continue
        if not side or not code or len(date) != 8 or qty <= 0 or qty != int(qty) or price <= 0:
            continue
        try:
            trade_date = settlement_to_trade_date(date)
        except ValueError:
            continue
        base = f"{date}|{code}|{side}|{int(qty)}|{price}|{amount}|{r.get('trd_af_bnc_qty')}"
        seq[base] += 1
        out.append({"broker": BROKERS["namu"], "stock_code": code, "stock_name": name or code, "trade_type": side,
                    "quantity": int(qty), "price": round(price), "amount": round(amount), "trade_date": trade_date,
                    "order_no": _key("namu", base, seq), "memo": f"나무 API {kind}"})
    return out


def convert_namu_executions(executions, confirmed):
    """주식일별주문체결조회 행 [(체결일, row)] → 미결제 임시 trades 행.

    (체결일, 종목, 구분)별로 체결수량을 합산하고, 이미 확정(종합거래내역) 적재된 수량을 뺀 나머지만 만든다.
    confirmed: {(trade_date, code, side): qty}. 단가는 체결금액/수량 평균. 형식 오류 행은 건너뛴다.
    """
    groups, names = {}, {}
    for date, r in executions:
        if not isinstance(r, dict):
            continue
        kind = str(r.get("sby_dit_cd_nm") or "")
        side = "매수" if kind.endswith("매수") else "매도" if kind.endswith("매도") else None
        code, name = _norm_code(r.get("iem_cd")), str(r.get("iem_nm") or "").strip()
        try:
            qty, amount = Decimal(str(r.get("tot_cns_qty"))), Decimal(str(r.get("cns_amt")))
        except (InvalidOperation, TypeError):
            continue
        if not side or not CODE_RE.match(code) or not qty.is_finite() or not amount.is_finite() \
                or qty <= 0 or qty != qty.to_integral_value() or amount <= 0:
            continue
        key = (date, code, side)
        total = groups.setdefault(key, [Decimal(0), Decimal(0)])
        total[0] += qty
        total[1] += amount
        names.setdefault(code, name)
    seq, out = collections.Counter(), []
    for (date, code, side), (qty, amount) in sorted(groups.items()):
        remain = int(qty) - int(confirmed.get((date, code, side), 0))
        if remain <= 0:
            continue
        price = amount / qty
        base = f"unsettled|{date}|{code}|{side}"
        seq[base] += 1
        out.append({"broker": BROKERS["namu"], "stock_code": code, "stock_name": names.get(code) or code,
                    "trade_type": side, "quantity": remain,
                    "price": int(price.quantize(Decimal(1), ROUND_HALF_UP)),
                    "amount": int((price * remain).quantize(Decimal(1), ROUND_HALF_UP)),
                    "trade_date": date, "order_no": _key("namu", base, seq), "memo": NAMU_UNSETTLED_MEMO})
    return out


def migrate_namu_trade_dates(conn) -> int:
    """기존 나무 확정 건의 trade_date(결제일)를 체결일로 1회 환산한다. 마커 테이블로 멱등 보장. 반환: 변경 건수."""
    conn.execute("CREATE TABLE IF NOT EXISTS app_migrations (name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
    if conn.execute("SELECT 1 FROM app_migrations WHERE name = ?", (NAMU_DATE_MIGRATION,)).fetchone():
        return 0
    rows = conn.execute("""SELECT id, trade_date FROM trades
                           WHERE order_no LIKE 'namu:%' AND (memo IS NULL OR memo != ?)""",
                        (NAMU_UNSETTLED_MEMO,)).fetchall()
    changes = []
    for row_id, settle in rows:
        try:
            changes.append((settlement_to_trade_date(str(settle)), row_id))
        except ValueError:
            logger.warning("나무 매매이력 날짜 환산 불가: id=%s", row_id)
    conn.executemany("UPDATE trades SET trade_date = ? WHERE id = ?", changes)
    conn.execute("INSERT INTO app_migrations (name, applied_at) VALUES (?, ?)", (NAMU_DATE_MIGRATION, now_text()))
    logger.info("나무 매매이력 날짜 환산(결제일→체결일): %d건", len(changes))
    return len(changes)


def convert_toss(rows, names):
    """토스 거래내역 → trades 행. 국내·결제완료·체결가 있는 매수/매도만."""
    seq, out = collections.Counter(), []
    for x in rows:
        if not isinstance(x, dict) or x.get("marketCountry") != "KR" or x.get("isCancellation"):
            continue
        if x.get("transactionType") not in ("BUY", "SELL"):
            continue
        settled = bool(x.get("settled"))
        if settled and x.get("filledPrice") is None:
            continue
        code = str(x.get("symbol") or "")
        try:
            qty, amount = float(x["quantity"]), float(x["amount"])
            # 미결제는 체결가가 없어(합산 내역) 금액/수량의 평균 단가로 대신한다.
            price = float(x["filledPrice"]) if settled else amount / qty
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
        if not code or qty <= 0 or qty != int(qty) or price <= 0:
            continue
        # transactionTime은 체결이 아니라 결제 처리시각(T+2)이므로 체결일로 환산한다.
        settle = str(x.get("settlementDate") or x.get("transactionTime") or "")[:10].replace("-", "")
        try:
            date = settlement_to_trade_date(settle)
        except ValueError:
            continue
        side = "매수" if x["transactionType"] == "BUY" else "매도"
        base = f"{x.get('transactionTime')}|{code}|{side}|{int(qty)}|{price}|{amount}|{x.get('settlementDate')}"
        if not settled:
            base = "unsettled|" + base
        seq[base] += 1
        out.append({"broker": BROKERS["toss"], "stock_code": code, "stock_name": names.get(code) or code,
                    "trade_type": side, "quantity": int(qty), "price": round(price), "amount": round(amount),
                    "trade_date": date, "order_no": _key("toss", base, seq),
                    "memo": "토스 API" if settled else UNSETTLED_MEMO})
    return out


def start_date(conn, prefix, today):
    """증권사별 마지막 적재 거래일 - LOOKBACK_DAYS (적재 이력 없으면 INITIAL_DAYS 전)."""
    row = conn.execute("SELECT MAX(trade_date) FROM trades WHERE order_no LIKE ? AND (memo IS NULL OR memo != ?)",
                       (f"{prefix}:%", NAMU_UNSETTLED_MEMO)).fetchone()
    if row and row[0]:
        start = datetime.strptime(row[0], "%Y%m%d") - timedelta(days=LOOKBACK_DAYS)
    else:
        start = today - timedelta(days=INITIAL_DAYS)
    return start.strftime("%Y%m%d")


def insert_trades(conn, rows):
    """order_no 중복·수동 입력(종목·일자·구분·수량·단가) 일치 건을 제외하고 적재. 반환: (inserted, skipped)."""
    have = {r[0] for r in conn.execute("SELECT order_no FROM trades WHERE order_no LIKE 'namu:%' OR order_no LIKE 'toss:%'")}
    manual = collections.Counter(
        (r[0], r[1], r[2], r[3], r[4]) for r in conn.execute(
            """SELECT stock_code, trade_date, trade_type, quantity, price FROM trades
               WHERE order_no IS NULL OR (order_no NOT LIKE 'namu:%' AND order_no NOT LIKE 'toss:%')"""))
    now, new, skipped = now_text(), [], 0
    for r in rows:
        match = (r["stock_code"], r["trade_date"], r["trade_type"], r["quantity"], r["price"])
        if r["order_no"] in have:
            skipped += 1
        elif manual[match] > 0:
            manual[match] -= 1
            skipped += 1
        else:
            have.add(r["order_no"])
            new.append(r)
    conn.executemany(
        """INSERT INTO trades (stock_code, stock_name, trade_type, quantity, price, amount, order_no,
                               account_no, account_name, trade_date, memo, created_at)
           VALUES (?,?,?,?,?,?,?,NULL,?,?,?,?)""",
        [(r["stock_code"], r["stock_name"], r["trade_type"], r["quantity"], r["price"], r["amount"], r["order_no"],
          r["broker"], r["trade_date"], r["memo"], now) for r in new])
    return len(new), skipped


def fetch_namu(start, end):
    import namu_service
    account_no = namu_service._env("NAMU_Account_ID")
    if not namu_service.ACCOUNT_RE.match(account_no):
        raise HTTPException(status_code=503, detail="나무증권 계좌(NAMU_Account_ID)가 설정되지 않았습니다.")
    rows = []
    chunk_start = datetime.strptime(start, "%Y%m%d")
    last = datetime.strptime(end, "%Y%m%d")
    while chunk_start <= last:
        chunk_end = min(chunk_start + timedelta(days=NAMU_CHUNK_DAYS - 1), last)
        body = {"Input_0": {"iqr_tp_cd": "1", "iqr_rge_cd": "1", "act_no": account_no,
                            "iqr_sta_dt": chunk_start.strftime("%Y%m%d"), "iqr_end_dt": chunk_end.strftime("%Y%m%d"),
                            "iem_llf_cd": "01", "act_trd_dtl_cd": "03"}}
        extra = None
        for _ in range(MAX_PAGES):
            data, headers = namu_service.call_namu("/common/inquiry/v1/totalTransaction", body, extra)
            output = data.get("Output_0", [])
            if not isinstance(output, list):
                raise HTTPException(status_code=502, detail="나무증권 거래내역 응답 형식이 올바르지 않습니다.")
            rows.extend(output)
            if headers.get("cts_flag") != "Y":
                break
            extra = {"cts": headers.get("cts", ""), "cts_flag": "Y"}
        else:
            raise HTTPException(status_code=502, detail="나무증권 거래내역 연속조회 한도를 초과했습니다.")
        chunk_start = chunk_end + timedelta(days=1)
    return rows


def fetch_namu_executions(days):
    """체결일별 주식일별주문체결조회(체결분만) → [(체결일, row)]. 응답 블록이 없으면 체결 없음."""
    import namu_service
    account_no = namu_service._env("NAMU_Account_ID")
    if not namu_service.ACCOUNT_RE.match(account_no):
        raise HTTPException(status_code=503, detail="나무증권 계좌(NAMU_Account_ID)가 설정되지 않았습니다.")
    rows = []
    for day in days:
        body = {"Input_0": {"orr_dt": day, "act_no": account_no, "orr_mkt_cd": "00", "ost_cns_dit": "1"}}
        extra = None
        for _ in range(MAX_PAGES):
            data, headers = namu_service.call_namu("/krstock/inquiry/v1/dailyOrderExecution", body, extra)
            output = data.get("Output_0", [])
            if output is None:
                output = []
            if not isinstance(output, list):
                raise HTTPException(status_code=502, detail="나무증권 체결내역 응답 형식이 올바르지 않습니다.")
            rows.extend((day, r) for r in output)
            if headers.get("cts_flag") != "Y":
                break
            extra = {"cts": headers.get("cts", ""), "cts_flag": "Y"}
        else:
            raise HTTPException(status_code=502, detail="나무증권 체결내역 연속조회 한도를 초과했습니다.")
    return rows


def namu_confirmed_quantities(conn, days):
    """확정(종합거래내역) 나무 건의 (체결일, 종목, 구분)별 수량 합."""
    if not days:
        return {}
    marks = ",".join("?" * len(days))
    rows = conn.execute(
        f"""SELECT trade_date, stock_code, trade_type, SUM(quantity) FROM trades
            WHERE order_no LIKE 'namu:%' AND (memo IS NULL OR memo != ?) AND trade_date IN ({marks})
            GROUP BY trade_date, stock_code, trade_type""", (NAMU_UNSETTLED_MEMO, *days)).fetchall()
    return {(r[0], r[1], r[2]): r[3] for r in rows}


def fetch_toss(start, end):
    import toss_service
    accounts = toss_service.get_toss_data("/api/v1/accounts")
    if not isinstance(accounts, list):
        raise HTTPException(status_code=502, detail="토스 계좌 응답 형식이 올바르지 않습니다.")
    rows = []
    # 날짜 필터가 결제일 기준이라 미결제(예상 결제일이 미래)까지 포함하도록 종료일을 넉넉히 늘린다.
    to = (datetime.strptime(end, "%Y%m%d") + timedelta(days=10)).strftime("%Y-%m-%d")
    params = {"transactionTypes": "BUY,SELL", "limit": 100,
              "from": f"{start[:4]}-{start[4:6]}-{start[6:]}", "to": to}
    for account in accounts:
        if not isinstance(account, dict) or account.get("accountSeq") is None:
            raise HTTPException(status_code=502, detail="토스 계좌 응답 형식이 올바르지 않습니다.")
        cursor = None
        for _ in range(MAX_PAGES):
            query = dict(params, cursor=cursor) if cursor else params
            page = toss_service.get_toss_data("/api/v1/transactions", params=query, account_seq=account["accountSeq"])
            if not isinstance(page, dict) or not isinstance(page.get("transactions"), list):
                raise HTTPException(status_code=502, detail="토스 거래내역 응답 형식이 올바르지 않습니다.")
            rows.extend(page["transactions"])
            if not page.get("hasNext") or not page.get("nextCursor"):
                break
            cursor = page["nextCursor"]
        else:
            raise HTTPException(status_code=502, detail="토스 거래내역 페이지 한도를 초과했습니다.")
    return rows


def toss_names(conn, codes):
    """토스 거래내역에는 종목명이 없어 holdings → 기존 trades → 토스 종목 목록 순으로 찾는다."""
    names = {}
    for table in ("holdings", "trades"):
        for code, name in conn.execute(f"SELECT stock_code, stock_name FROM {table}"):
            if code in codes and name and name != code:
                names.setdefault(code, name)
    missing = codes - set(names)
    if missing:
        try:
            import toss_service
            toss_service._load_universe()
            for market in toss_service._universe.values():
                for item in market.get("items", []):
                    if item["symbol"] in missing and item.get("name"):
                        names.setdefault(item["symbol"], item["name"])
        except Exception:
            logger.warning("토스 종목명 조회 실패 — 종목코드로 저장", exc_info=True)
    return names


def _sync_broker(prefix, today):
    end = today.strftime("%Y%m%d")
    with holdings_sync.get_db() as conn:
        if prefix == "namu":
            migrate_namu_trade_dates(conn)
        start = start_date(conn, prefix, today)
    executions, unsettled_error, days = None, None, []
    if prefix == "namu":
        rows = convert_namu(fetch_namu(start, end))
        days = namu_unsettled_days(today)
        try:
            executions = fetch_namu_executions(days)
        except HTTPException as error:  # 확정 건 적재는 계속하고, 기존 임시 건은 유지
            logger.warning("나무 미결제 체결 조회 실패: %s", error.detail)
            unsettled_error = str(error.detail)
    else:
        raw = fetch_toss(start, end)
        with holdings_sync.get_db() as conn:
            names = toss_names(conn, {str(x.get("symbol")) for x in raw if isinstance(x, dict) and x.get("symbol")})
        rows = convert_toss(raw, names)
    try:
        with holdings_sync.get_db() as conn:
            if prefix == "toss":  # 미결제 임시 건은 매번 지우고 다시 적재(결제되면 확정 건으로 대체)
                conn.execute("DELETE FROM trades WHERE order_no LIKE 'toss:%' AND memo = ?", (UNSETTLED_MEMO,))
            inserted, skipped = insert_trades(conn, rows)
            unsettled = None
            if executions is not None:  # 나무: 확정 건 반영 후 남는 체결분만 임시 건으로 다시 적재
                conn.execute("DELETE FROM trades WHERE order_no LIKE 'namu:%' AND memo = ?", (NAMU_UNSETTLED_MEMO,))
                temp = convert_namu_executions(executions, namu_confirmed_quantities(conn, days))
                unsettled = insert_trades(conn, temp)[0]
    except sqlite3.Error:
        logger.exception("매매이력 적재 실패: %s", prefix)
        raise HTTPException(status_code=500, detail="매매이력 DB 반영에 실패했습니다.") from None
    logger.info("매매이력 동기화(%s) %s~%s: 신규 %d, 중복 %d%s", prefix, start, end, inserted, skipped,
                "" if unsettled is None else f", 미결제 {unsettled}")
    result = {"from": start, "to": end, "fetched": len(rows), "inserted": inserted, "skipped": skipped}
    if prefix == "namu":
        if unsettled is not None:
            result["unsettled"] = unsettled
        if unsettled_error:
            result["unsettled_error"] = unsettled_error
    return result


def sync_trades(force: bool = False) -> dict:
    """나무·토스 체결내역을 trades에 증분 적재한다. 증권사별로 독립 처리(한쪽 실패해도 다른 쪽 진행)."""
    global _last_result, _last_synced_at
    with _sync_lock:
        if not force and _last_result and time.monotonic() - _last_synced_at < SYNC_THROTTLE:
            return dict(_last_result, cached=True)
        today = datetime.now(KST).replace(tzinfo=None)
        result = {"synced_at": now_text(), "cached": False}
        for prefix in BROKERS:
            try:
                result[prefix] = _sync_broker(prefix, today)
            except HTTPException as error:
                logger.warning("매매이력 동기화 실패(%s): %s", prefix, error.detail)
                result[prefix] = {"error": str(error.detail)}
        if all("error" not in result[p] for p in BROKERS):
            _last_result, _last_synced_at = result, time.monotonic()
        return result


@router.post("/sync")
def post_sync(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return sync_trades()


@router.get("/status")
def get_status(response: Response) -> Optional[dict]:
    response.headers["Cache-Control"] = "no-store"
    with holdings_sync.get_db() as conn:
        rows = conn.execute(
            """SELECT account_name, COUNT(*), MAX(trade_date) FROM trades
               WHERE order_no LIKE 'namu:%' OR order_no LIKE 'toss:%' GROUP BY account_name""").fetchall()
    return {"last": _last_result, "counts": {r[0]: {"count": r[1], "last_trade_date": r[2]} for r in rows}}
