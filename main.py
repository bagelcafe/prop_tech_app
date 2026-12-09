from fastapi import FastAPI, Query, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse, FileResponse, HTMLResponse
from services import service
from typing import Optional, List
from pydantic import BaseModel
import logging
import os
from datetime import datetime
from dateutil.relativedelta import relativedelta
from datetime import datetime
from dateutil.relativedelta import relativedelta
from stats_service import stats_service
from contextlib import asynccontextmanager

# Kiwoom App Integration
from kiwoom_fastapi.main import app as kiwoom_app
from toss_service import router as toss_router
from namu_service import router as namu_router
from trade_sync import router as trade_sync_router
from toss_realtime import router as toss_realtime_router
from bot_router import router as bot_router
import trailing_bot
import auth

# --- 로깅 설정 ---
# 앱/봇 로거를 INFO로 올려 감시봇 tick·서킷브레이커 로그가 컨테이너 stdout에 보이도록 한다.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("trailing_bot").setLevel(logging.INFO)
DATA_DIR = os.getenv("APP_DATA_DIR", ".")
LOG_DIR = os.path.join(DATA_DIR, "log")
os.makedirs(LOG_DIR, exist_ok=True)

# --- 환경변수 수동 로드 ---
ENV_PATH = ".env"
if os.path.exists(ENV_PATH):
    with open(ENV_PATH, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                key, _, value = line.partition("=")
                os.environ[key.strip()] = value.strip()

ENABLE_ADSENSE = os.environ.get("ENABLE_ADSENSE", "false").lower() == "true"



def get_today_logger():
    """오늘 날짜에 해당하는 로거를 반환"""
    today_str = datetime.now().strftime("%Y%m%d")
    log_filename = f"service_log_{today_str}.log"
    log_path = os.path.join(LOG_DIR, log_filename)
    
    logger = logging.getLogger("service_logger")
    logger.setLevel(logging.INFO)
    
    # 중복 핸들러 방지
    if not logger.handlers:
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
        formatter = logging.Formatter("%(asctime)s - %(client_ip)s - %(message)s")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
        
    return logger

@asynccontextmanager
async def lifespan(application: FastAPI):
    import asyncio
    async with kiwoom_app.router.lifespan_context(kiwoom_app):
        bot_task = asyncio.create_task(trailing_bot.tick_loop(), name="trailing-bot-tick")
        try:
            yield
        finally:
            bot_task.cancel()
            try:
                await bot_task
            except asyncio.CancelledError:
                pass
            except Exception:
                logging.getLogger("trailing_bot").exception("봇 tick 루프 종료 중 오류")


# API 문서(/docs, /redoc, /openapi.json)는 엔드포인트 지도를 노출하므로 기본 비공개.
_docs = auth.docs_enabled()
app = FastAPI(
    lifespan=lifespan,
    docs_url="/docs" if _docs else None,
    redoc_url="/redoc" if _docs else None,
    openapi_url="/openapi.json" if _docs else None,
)
app.include_router(auth.router)
app.include_router(toss_router)
app.include_router(namu_router)
app.include_router(trade_sync_router)
app.include_router(toss_realtime_router)
app.include_router(bot_router)

# 인증 미들웨어(HTTP + WebSocket 모두 검사). /api/*, /kiwoom/* 는 auth.PUBLIC_PATHS 를 제외하고 로그인 필요.
# 접속 기록 미들웨어보다 먼저 등록 → 안쪽에서 실행되어 거부(401/403)도 접속 로그에 남는다.
app.add_middleware(auth.AuthMiddleware)

# 미들웨어: 접속 기록 로깅
@app.middleware("http")
async def log_requests(request: Request, call_next):
    # 요청 정보 추출
    client_ip = request.client.host if request.client else "unknown"
    method = request.method
    url = request.url.path
    query = str(request.url.query)
    
    # 처리 수행
    response = await call_next(request)
    
    # 로깅 (응답 상태 포함)
    status_code = response.status_code
    
    # 정적 파일 외의 API 호출만 기록하거나, 전체 기록하거나. 
    # 요구사항: 접속 기록 정보 -> 전체 기록이 안전.
    if not url.startswith("/static") and url != "/favicon.ico":
        # 1. 기존 파일 로깅 (디버깅용 유지)
        logger = get_today_logger()
        log_msg = f"{method} {url} ?{query} => Status: {status_code}"
        logger.info(log_msg, extra={"client_ip": client_ip})
        
        # 2. 통계 서비스 집계 (JSON 저장)
        stats_service.record_request(client_ip)
        
    return response

# React 빌드 경로
_react_dist = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "dist")

# React 빌드 에셋 서빙 (/assets/...)
_react_assets = os.path.join(_react_dist, "assets")
if os.path.isdir(_react_assets):
    app.mount("/assets", StaticFiles(directory=_react_assets), name="react-assets")

# 기타 정적 파일(프로필 이미지 등) — /static/ 에서 서빙
# index.html 은 React SPA 가 담당하므로 제외됨
app.mount("/static", StaticFiles(directory="static"), name="static")

# React 조건검색 화면은 /kiwoom API 서브앱보다 먼저 처리해야 한다.
@app.get("/kiwoom/conditions", include_in_schema=False)
def serve_condition_search_page():
    return _serve_spa()

# Mount Kiwoom Sub-App (API only — UI is now served by the root React app)
app.mount("/kiwoom", kiwoom_app)

class RegionOption(BaseModel):
    code: str
    label: str
    dong_name: str

class TradeItem(BaseModel):
    type: str # 매매, 전세, 월세
    apt_name: str
    dong: str
    price: str
    price_num: int
    area: str
    pyung: float
    floor: str
    build_year: str
    date: str

@app.get("/api/config")
def get_config():
    return {"enable_adsense": ENABLE_ADSENSE}

@app.get("/api/regions", response_model=List[RegionOption])
def search_regions(query: str = Query(..., min_length=1)):
    """
    Search for legal dong codes by name.
    """
    results = service.search_lawd_codes(query)
    return results

@app.get("/api/search", response_model=List[TradeItem])
def search_apt_data(
    code: str = Query(...), 
    dong: Optional[str] = Query(None), 
    type: str = Query("all", enum=["all", "sale", "jeonse"]),
    start_month: Optional[str] = Query(None, min_length=6, max_length=6),
    end_month: Optional[str] = Query(None, min_length=6, max_length=6)
):
    """
    Fetch real estate data based on Lawd Code and Dong Name.
    Code: 5-digit region code
    Dong: Specific dong name for filtering (Optional, if empty returns whole district)
    Type: Transaction type (all, sale, jeonse)
    StartMonth, EndMonth: YYYYMM format (optional)
    """
    # handle empty string explicitly if frontend sends it
    if dong == "": 
        dong = None
        
    data = service.get_real_estate_data(code, dong, type, start_month, end_month)
    return data

@app.get("/api/visitors")
def get_visitors():
    """공개 사이드바용 방문자 수(숫자만). IP·URL 로그가 담긴 /api/stats 는 로그인 필요."""
    today = datetime.now().strftime("%Y-%m-%d")
    data = stats_service.get_stats(today, today)
    today_record = next((h for h in data.get("history", []) if h.get("date") == today), {})
    return {
        "today_visitors": int(today_record.get("visitors", 0) or 0),
        "total_visitors": int(data.get("summary", {}).get("total_visitors", 0) or 0),
    }

@app.get("/api/stats")
def get_stats(
    start_date: Optional[str] = Query(None, description="Start date (YYYY-MM-DD)"),
    end_date: Optional[str] = Query(None, description="End date (YYYY-MM-DD)")
):
    """통계 서비스(JSON)를 통해 접속 통계 반환"""
    
    # 1. 오늘 날짜 로그 (실시간 모니터링용)
    today_str = datetime.now().strftime("%Y%m%d")
    today_date_str = datetime.now().strftime("%Y-%m-%d")
    log_filename = f"service_log_{today_str}.log"
    log_path = os.path.join(LOG_DIR, log_filename)
    
    logs = []
    if os.path.exists(log_path):
        try:
            with open(log_path, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        parts = line.split(" - ", 2)
                        if len(parts) >= 3:
                            time_part = parts[0].split(",")[0]
                            ip_part = parts[1]
                            msg_part = parts[2]
                            
                            if "=> Status:" in msg_part:
                                req_info, status_str = msg_part.split("=> Status:")
                                status = int(status_str.strip())
                                url = req_info.strip()
                            else:
                                url = msg_part.strip()
                                status = 0
                                
                            logs.append({
                                "time": time_part,
                                "ip": ip_part,
                                "url": url,
                                "status": status
                            })
                    except: continue
        except: pass

    # 2. 통계 정보 (JSON 기반)
    # 기본값 설정: 최근 7일
    today_date = datetime.now().date()
    
    target_end_str = end_date if end_date else today_date.strftime("%Y-%m-%d")
    
    if start_date:
        target_start_str = start_date
    else:
        # End date 기준 6일 전
        end_dt = datetime.strptime(target_end_str, "%Y-%m-%d").date()
        target_start_str = (end_dt - relativedelta(days=6)).strftime("%Y-%m-%d")

    # JSON 서비스 호출
    stats_data = stats_service.get_stats(target_start_str, target_end_str)

    return {
        "today_logs": logs,
        "history": stats_data["history"],
        "summary": stats_data["summary"],
        "period": {
            "start": target_start_str,
            "end": target_end_str
        }
    }


# ── SPA 라우트 — 반드시 모든 API 라우트보다 마지막에 등록 ─────────────────
def _serve_spa():
    react_index = os.path.join(_react_dist, "index.html")
    if os.path.isfile(react_index):
        # 배포 후 브라우저가 이전 index.html(이전 번들 해시)을 쓰지 않도록 매번 재검증
        return FileResponse(react_index, headers={"Cache-Control": "no-cache"})
    return HTMLResponse(
        content="<h2>React build not found.</h2><p>Run <code>cd frontend && npm run build</code></p>",
        status_code=503,
    )

@app.get("/")
def read_root():
    return _serve_spa()

@app.get("/{full_path:path}")
def spa_fallback(full_path: str):
    return _serve_spa()
