"""증권사 API 보유종목 → holdings 테이블 mirror 동기화 공통 로직 (나무·토스 공용).

설계: NAMU_OPENAPI_DESIGN.md §4.4, WATCHLIST_DESIGN.md "개선 설계"
"""
import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional

from fastapi import HTTPException


logger = logging.getLogger("holdings_sync")
KST = timezone(timedelta(hours=9))
DATA_DIR = os.getenv("APP_DATA_DIR", os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(DATA_DIR, "trades.db")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS broker_sync_state (
            broker        TEXT PRIMARY KEY,
            synced_at     TEXT NOT NULL,
            item_count    INTEGER NOT NULL,
            cash_amount   INTEGER NOT NULL,
            eval_amount   INTEGER NOT NULL,
            buy_amount    INTEGER NOT NULL,
            last_error    TEXT,
            last_error_at TEXT
        )
    """)


def now_text():
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")


def to_decimal(value):
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, TypeError):
        raise ValueError("Invalid number") from None
    if not number.is_finite():
        raise ValueError("Invalid number")
    return number


def merge_positions(positions):
    """(code, name, qty: Decimal, cost: Decimal) 목록을 종목코드 기준으로 합산해 holdings 행으로 만든다.

    수량 0은 제외, 수량은 정수여야 하며 평균단가는 cost/qty (소수 2자리 반올림). 형식 오류 시 ValueError.
    """
    merged = {}
    for code, name, qty, cost in positions:
        if qty < 0 or cost < 0 or qty != qty.to_integral_value():
            raise ValueError("Invalid position")
        if qty == 0:
            continue
        item = merged.setdefault(code, {"stock_code": code, "stock_name": name, "quantity": Decimal(0), "cost": Decimal(0)})
        item["quantity"] += qty
        item["cost"] += cost
    items = []
    for item in merged.values():
        avg = (item["cost"] / item["quantity"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if avg <= 0:
            raise ValueError("Invalid position")
        items.append({"stock_code": item["stock_code"], "stock_name": item["stock_name"],
                      "quantity": int(item["quantity"]), "avg_buy_price": avg})
    return items


def apply_holdings(conn, broker, items, allow_empty):
    """holdings(broker)를 items로 교체한다. 반환: (added, updated, removed).

    items가 비었고 DB에 행이 있을 때는 allow_empty=True(계좌가 정말 비었음을 확인)인 경우에만 삭제한다.
    """
    existing = {row["stock_code"] for row in conn.execute("SELECT stock_code FROM holdings WHERE broker = ?", (broker,))}
    if not items and existing and not allow_empty:
        raise HTTPException(status_code=502, detail="보유종목 응답이 일관되지 않아 동기화를 중단했습니다.")
    now = now_text()
    codes = {item["stock_code"] for item in items}
    for item in items:
        conn.execute(
            """INSERT INTO holdings (broker, stock_code, stock_name, quantity, avg_buy_price, updated_at)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(broker, stock_code)
               DO UPDATE SET stock_name=excluded.stock_name,
                             quantity=excluded.quantity,
                             avg_buy_price=excluded.avg_buy_price,
                             updated_at=excluded.updated_at""",
            (broker, item["stock_code"], item["stock_name"], item["quantity"], float(item["avg_buy_price"]), now),
        )
    removed = existing - codes
    conn.executemany("DELETE FROM holdings WHERE broker = ? AND stock_code = ?", [(broker, code) for code in removed])
    return len(codes - existing), len(codes & existing), len(removed)


HELD_BROKERS = ("namuh", "toss")


def remove_held_from_watchlist(conn):
    """나무·토스 보유종목에 있는 종목은 관심종목에서 삭제한다(보유종목 리스트와 중복 표시 방지). 반환: 삭제 건수."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='watchlist'").fetchone():
        return 0
    placeholders = ",".join("?" * len(HELD_BROKERS))
    return conn.execute(
        f"DELETE FROM watchlist WHERE stock_code IN (SELECT stock_code FROM holdings WHERE broker IN ({placeholders}))",
        HELD_BROKERS,
    ).rowcount


def sync_to_db(broker, items, totals, allow_empty):
    """한 트랜잭션으로 holdings(broker) 반영 + broker_sync_state 성공 기록. 반환: 동기화 결과 dict."""
    synced_at = now_text()
    try:
        with get_db() as conn:
            init_db(conn)
            added, updated, removed = apply_holdings(conn, broker, items, allow_empty)
            watchlist_removed = remove_held_from_watchlist(conn)
            conn.execute(
                """INSERT INTO broker_sync_state (broker, synced_at, item_count, cash_amount, eval_amount, buy_amount,
                                                  last_error, last_error_at)
                   VALUES (?,?,?,?,?,?,NULL,NULL)
                   ON CONFLICT(broker) DO UPDATE SET synced_at=excluded.synced_at, item_count=excluded.item_count,
                       cash_amount=excluded.cash_amount, eval_amount=excluded.eval_amount,
                       buy_amount=excluded.buy_amount, last_error=NULL, last_error_at=NULL""",
                (broker, synced_at, len(items), totals["cash_amount"], totals["eval_amount"], totals["buy_amount"]),
            )
    except sqlite3.Error:
        logger.exception("보유종목 동기화 DB 반영 실패: %s", broker)
        raise HTTPException(status_code=500, detail="보유종목 동기화 DB 반영에 실패했습니다.") from None
    logger.info("보유종목 동기화 완료(%s): %d종목 (추가 %d, 갱신 %d, 삭제 %d)", broker, len(items), added, updated, removed)
    if watchlist_removed:
        logger.info("보유종목과 겹치는 관심종목 %d건 삭제", watchlist_removed)
    return {"synced_at": synced_at, "cached": False, "item_count": len(items),
            "added": added, "updated": updated, "removed": removed, "watchlist_removed": watchlist_removed, **totals}


def record_error(broker, message):
    try:
        with get_db() as conn:
            init_db(conn)
            conn.execute(
                """INSERT INTO broker_sync_state (broker, synced_at, item_count, cash_amount, eval_amount, buy_amount,
                                                  last_error, last_error_at)
                   VALUES (?, '', 0, 0, 0, 0, ?, ?)
                   ON CONFLICT(broker) DO UPDATE SET last_error=excluded.last_error, last_error_at=excluded.last_error_at""",
                (broker, message, now_text()),
            )
    except sqlite3.Error:
        logger.exception("동기화 오류 기록 실패: %s", broker)


def get_sync_state(broker) -> Optional[dict]:
    with get_db() as conn:
        init_db(conn)
        row = conn.execute("SELECT * FROM broker_sync_state WHERE broker = ?", (broker,)).fetchone()
    return dict(row) if row else None
