"""나무증권(NH투자증권) Open API 연동 — 지정 계좌 국내주식 잔고를 holdings(namuh)에 동기화한다.

조회 전용이며 주문 API는 사용하지 않는다. 설계: NAMU_OPENAPI_DESIGN.md
"""
import json
import logging
import os
import re
import tempfile
import threading
import time
from typing import Optional

import requests
from fastapi import APIRouter, HTTPException, Response

import holdings_sync
from holdings_sync import merge_positions, record_error, sync_to_db, to_decimal


logger = logging.getLogger("namu")
router = APIRouter(prefix="/api/namu", tags=["namu"])
BASE_URL = "https://api.nhplug.com:8443"
BROKER = "namuh"

CALL_INTERVAL = 1.1       # 연속 호출 시 429 발생(실측) → 호출 간 최소 간격(초)
RATE_LIMIT_RETRIES = 3
MAX_PAGES = 20
SYNC_THROTTLE = 60        # 마지막 성공 후 이 시간(초) 내 재요청은 직전 결과 반환

CODE_RE = re.compile(r"^[A-Z0-9]{6}$")
ACCOUNT_RE = re.compile(r"^\d{11}$")
# 정상 응답 코드(실측): 00000 조회 완료, 00218 연속조회 데이터 남음, 00166 연속조회 마지막 페이지 완료
# 계좌 요약(Output_0) 합계는 마지막 페이지에만 채워진다.
SUCCESS_CODES = {"00000", "00166", "00218"}
# 무효 토큰은 HTTP 400 + IGW40043 으로 온다(실측). 다른 곳에서 재발급하면 기존 토큰이 폐기된다.
INVALID_TOKEN_CODE = "IGW40043"
BALANCE_INPUT = {"bnc_bse_cd": "1", "ltg_aot_dit_cd": "9", "aet_bse": "2", "qut_dit_cd": "UNT", "aly_qut_cd": "2"}
EXECUTION_PATH = "/krstock/inquiry/v1/dailyOrderExecution"
EXECUTION_MESSAGE_HINTS = (
    "휴장", "휴일", "공휴일", "영업일", "거래일", "주문일", "조회일", "당일", "미래", "과거",
    "조회", "기간", "시간", "계좌", "체결", "데이터", "없", "아닙", "불가", "오류", "입력",
    "범위", "잘못", "가능", "이전", "이후", "초과", "미만", "이상", "제한",
)

_token_lock = threading.Lock()
_history_lock = threading.Lock()
_token = None
_token_expires_at = 0.0
_call_lock = threading.Lock()
_last_call_at = 0.0
_sync_lock = threading.Lock()
_last_result = None
_last_synced_at = 0.0


def _env(name):
    return os.getenv(name, "").strip().strip("\"'")


def _history_path():
    return os.path.join(holdings_sync.DATA_DIR, "namu_token_history.json")


def _read_token_history():
    try:
        with open(_history_path(), encoding="utf-8") as file:
            history = json.load(file)
    except FileNotFoundError:
        return []
    if not isinstance(history, list) or not all(
        isinstance(item, dict)
        and isinstance(item.get("issued_at"), str)
        and item.get("reason") in ("initial", "expired", "invalidated")
        and item.get("ip") is None
        and (set(item) == {"issued_at", "reason", "ip"} or (
            set(item) == {"issued_at", "reason", "ip", "origin"}
            and item["origin"] == "127.0.0.1"
        ))
        for item in history
    ):
        raise ValueError("Invalid token history")
    return history


def _record_token_history(reason):
    with _history_lock:
        history = _read_token_history()
        history.append({"issued_at": holdings_sync.now_text(), "reason": reason, "ip": None, "origin": "127.0.0.1"})
        path = _history_path()
        fd, temporary = tempfile.mkstemp(prefix=".namu_token_history-", dir=os.path.dirname(path))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(history, file, ensure_ascii=False)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def get_token(previous_token=None):
    global _token, _token_expires_at
    with _token_lock:
        if _token and _token_expires_at > time.monotonic() and _token != previous_token:
            return _token
        app_key, app_secret = _env("NAMU_APP_KEY"), _env("NAMU_APP_SECRET")
        if not app_key or not app_secret:
            raise HTTPException(status_code=503, detail="나무증권 API 인증 정보가 설정되지 않았습니다.")
        try:
            _wait_call_slot()
            response = requests.post(
                f"{BASE_URL}/oauth2/token",
                data={"appkey": app_key, "appsecretkey": app_secret, "grant_type": "client_credentials", "scope": "oob"},
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=15,
            )
            if not response.ok:
                raise HTTPException(status_code=502, detail="나무증권 인증에 실패했습니다. 인증 정보를 확인하세요.")
            data = response.json()
            token = data.get("access_token")
            expires_in = int(data.get("expires_in", 0))
            if not token or expires_in <= 0:
                raise ValueError("Invalid token response")
            reason = "invalidated" if previous_token else ("expired" if _token else "initial")
            _token = token
            _token_expires_at = time.monotonic() + max(0, expires_in - 60)
            try:
                _record_token_history(reason)
            except (OSError, ValueError, TypeError):
                logger.exception("나무증권 토큰 발급 이력 저장 실패")
                raise HTTPException(status_code=500, detail="나무증권 토큰은 발급됐지만 이력을 저장하지 못했습니다.") from None
            return _token
        except (requests.RequestException, ValueError, TypeError, AttributeError):
            raise HTTPException(status_code=502, detail="나무증권 인증 서버에 연결할 수 없습니다.") from None


def _wait_call_slot():
    global _last_call_at
    with _call_lock:
        wait = _last_call_at + CALL_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call_at = time.monotonic()


def _is_invalid_token(response):
    if response.status_code == 401:
        return True
    if response.status_code != 400:
        return False
    try:
        return str(response.json().get("rsp_cd")) == INVALID_TOKEN_CODE
    except (ValueError, AttributeError):
        return False


def _log_execution_failure(body, response_status, rsp_cd=None, rsp_msg=None):
    input_block = body.get("Input_0") if isinstance(body, dict) else None
    day = input_block.get("orr_dt") if isinstance(input_block, dict) else None
    if not isinstance(day, str) or not re.fullmatch(r"[0-9]{8}", day):
        day = "invalid"
    code = str(rsp_cd) if rsp_cd is not None else "-"
    if not re.fullmatch(r"(?:[0-9]{1,5}|IGW[0-9]{5})|-", code):
        code = "invalid"
    hints = [word for word in EXECUTION_MESSAGE_HINTS if isinstance(rsp_msg, str) and word in rsp_msg]
    logger.warning(
        "나무 체결조회 진단: 주문일=%s HTTP=%s rsp_cd=%s 메시지단서=%s",
        day, response_status, code, ",".join(hints) if hints else "없음",
    )


def call_namu(path, body, extra_headers=None):
    """POST 호출 후 (응답 JSON, 응답 헤더)를 반환한다. HTTP 200이어도 rsp_cd 오류면 실패 처리."""
    token = get_token()
    headers = {"Content-Type": "application/json;charset=utf-8", "Authorization": f"Bearer {token}"}
    headers.update(extra_headers or {})
    response = None
    try:
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            _wait_call_slot()
            response = requests.post(f"{BASE_URL}{path}", json=body, headers=headers, timeout=15)
            if _is_invalid_token(response):
                token = get_token(previous_token=token)
                headers["Authorization"] = f"Bearer {token}"
                _wait_call_slot()
                response = requests.post(f"{BASE_URL}{path}", json=body, headers=headers, timeout=15)
            if response.status_code != 429 or attempt == RATE_LIMIT_RETRIES:
                break
            time.sleep(2 ** attempt)
        if response.status_code == 429:
            if path == EXECUTION_PATH:
                _log_execution_failure(body, response.status_code)
            raise HTTPException(status_code=429, detail="나무증권 호출 한도를 초과했습니다. 잠시 후 다시 시도하세요.")
        if not response.ok:
            if path == EXECUTION_PATH:
                _log_execution_failure(body, response.status_code)
            raise HTTPException(status_code=502, detail=f"나무증권 조회에 실패했습니다. (HTTP {response.status_code})")
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Invalid response")
        rsp_cd = data.get("rsp_cd")
        if rsp_cd is not None and str(rsp_cd) not in SUCCESS_CODES:
            if path == EXECUTION_PATH:
                _log_execution_failure(body, response.status_code, rsp_cd, data.get("rsp_msg"))
                if not re.fullmatch(r"(?:[0-9]{1,5}|IGW[0-9]{5})", str(rsp_cd)):
                    raise HTTPException(status_code=502, detail="나무증권 체결조회 오류 코드 형식이 올바르지 않습니다.")
            else:
                logger.warning("나무증권 응답 오류: path=%s rsp_cd=%s", path, rsp_cd)
            raise HTTPException(status_code=502, detail=f"나무증권 조회에 실패했습니다. (코드 {rsp_cd})")
        return data, response.headers
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        if path == EXECUTION_PATH:
            _log_execution_failure(body, response.status_code if response is not None else "연결실패")
        raise HTTPException(status_code=502, detail="나무증권 서버에 연결할 수 없습니다.") from None


def aggregate_items(rows):
    """잔고유형(현금/융자)별 행을 종목코드 기준으로 합산한다. 수량 0 행은 제외. 형식 오류 시 ValueError.

    잔고수량 0 행은 종목코드·종목명이 빈 채로 올 수 있어(실측: 미결제수량만 남은 행) 코드·이름 검증 전에 건너뛴다.
    """
    positions = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid item")
        qty = to_decimal(row.get("rsdl_qty"))
        if qty == 0:
            continue
        code = str(row.get("iem_cd", "")).strip()
        if len(code) == 7 and code[0].isalpha():
            code = code[1:]  # ETN 등 Q580039 → 580039 (키움 normalize_stock_code와 동일 규칙)
        name = str(row.get("iem_nm", "")).strip()
        price = to_decimal(row.get("phs_pr"))
        if not CODE_RE.match(code) or not name or price < 0:
            raise ValueError("Invalid item")
        positions.append((code, name, qty, qty * price))
    return merge_positions(positions)


def fetch_current_price(stock_code):
    """국내 상장 종목의 현재가를 조회해 정수 원 단위로 반환한다."""
    code = str(stock_code).strip().upper()
    if not CODE_RE.match(code):
        raise ValueError("Invalid stock code")
    data, _ = call_namu(
        "/krstock/quote/v1/currentPrice",
        {"Input_0": {"iem_cd": code, "market_cd": "KRX"}},
    )
    output = data.get("Output_0")
    if not isinstance(output, dict):
        raise HTTPException(status_code=502, detail="나무증권 현재가 응답 형식이 올바르지 않습니다.")
    try:
        price = to_decimal(output.get("stck_prpr"))
    except ValueError:
        raise HTTPException(status_code=502, detail="나무증권 현재가 응답 형식이 올바르지 않습니다.") from None
    if price <= 0 or price != price.to_integral_value():
        raise HTTPException(status_code=502, detail="나무증권 현재가 응답 형식이 올바르지 않습니다.")
    return int(price)


def fetch_balance(account_no):
    """연속조회를 모두 받은 뒤 (계좌 요약, 합산된 종목 목록)을 반환한다. 중간 실패 시 전체 실패."""
    body = {"Input_0": dict(BALANCE_INPUT, act_no=account_no)}
    rows, summary, extra = [], None, None
    for _ in range(MAX_PAGES):
        data, headers = call_namu("/krstock/inquiry/v1/balance", body, extra)
        output0, output1 = data.get("Output_0"), data.get("Output_1", [])
        if not isinstance(output0, dict) or not isinstance(output1, list):
            raise HTTPException(status_code=502, detail="나무증권 잔고 응답 형식이 올바르지 않습니다.")
        summary = output0
        rows.extend(output1)
        if headers.get("cts_flag") != "Y":
            break
        extra = {"cts": headers.get("cts", ""), "cts_flag": "Y"}
    else:
        raise HTTPException(status_code=502, detail="나무증권 잔고 연속조회 한도를 초과했습니다.")
    try:
        totals = {key: int(to_decimal(summary.get(field, 0))) for key, field in
                  (("cash_amount", "dca"), ("eval_amount", "tot_eal_amt"), ("buy_amount", "tot_byn_amt"))}
        items = aggregate_items(rows)
    except ValueError:
        raise HTTPException(status_code=502, detail="나무증권 잔고 응답 형식이 올바르지 않습니다.") from None
    return totals, items


def sync_holdings(force: bool = False) -> dict:
    """지정 계좌 잔고를 조회해 holdings(namuh)에 반영한다. 60초 내 재요청은 직전 결과(cached)를 반환."""
    global _last_result, _last_synced_at
    with _sync_lock:
        if not force and _last_result and time.monotonic() - _last_synced_at < SYNC_THROTTLE:
            return dict(_last_result, cached=True)
        account_no = _env("NAMU_Account_ID")
        try:
            if not ACCOUNT_RE.match(account_no):
                raise HTTPException(status_code=503, detail="나무증권 계좌(NAMU_Account_ID)가 설정되지 않았습니다.")
            totals, items = fetch_balance(account_no)
            # 종목 0건인데 평가금액이 있으면 일시 오류로 보고 전량 삭제하지 않는다
            result = sync_to_db(BROKER, items, totals, allow_empty=totals["eval_amount"] == 0)
        except HTTPException as error:
            record_error(BROKER, str(error.detail))
            raise
        _last_result = result
        _last_synced_at = time.monotonic()
        return dict(_last_result)


def get_sync_state() -> Optional[dict]:
    return holdings_sync.get_sync_state(BROKER)


@router.post("/sync")
def post_sync(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return sync_holdings()


@router.get("/status")
def get_status(response: Response):
    response.headers["Cache-Control"] = "no-store"
    configured = bool(_env("NAMU_APP_KEY") and _env("NAMU_APP_SECRET") and ACCOUNT_RE.match(_env("NAMU_Account_ID")))
    return {"configured": configured, "state": get_sync_state()}


@router.get("/token-history")
def get_token_history(response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        with _history_lock:
            return {"items": list(reversed(_read_token_history()))}
    except (OSError, ValueError, TypeError):
        logger.exception("나무증권 토큰 발급 이력 조회 실패")
        raise HTTPException(status_code=500, detail="나무증권 토큰 발급 이력을 읽을 수 없습니다.") from None
