# Changelog

설계·기능이 변경될 때마다 이 파일을 **함께 수정**한다 (최신 항목이 위). 관련 설계 문서(`*_DESIGN.md`, `README.md`)도 같이 갱신한다.

형식: `## YYYY-MM-DD` 아래에 Added / Changed / Fixed / Docs 로 구분.

## 2026-12-29

### Added (나무 미결제 체결 조회 실패 진단)
- `namu_service.py`: 체결조회 실패 시 검증된 주문일·HTTP 상태·응답 코드와 오류 메시지의 허용된 단서만 기록해 실패 날짜를 식별한다. 계좌번호·토큰·메시지 원문은 기록하지 않고 기존 오류 응답과 동기화 동작을 유지한다.
- `test_namu_service.py`, `NAMU_OPENAPI_DESIGN.md`: 연속 날짜 중 실패 진단과 민감정보 미노출을 검증하고 로그 범위·제약을 명시했다.

### Fixed (종목조회 화면의 키움 시세 의존 제거)
- `frontend/src/pages/KiwoomPage.tsx`: 관심·보유종목 선택과 검색 결과의 상세·차트를 토스 종목 정보와 캔들로 조회하고 키움 토큰 상태·갱신을 제거했다. 일봉 기반 등락·시가·고저·거래량과 기존 매매이력·보유단가선을 유지하며 토스에 없는 지표는 표시하지 않는다. 빠른 종목 전환 시 이전 응답이 현재 선택을 덮어쓰지 않는다.
- `frontend/src/api/index.ts`, `TOSS_OPENAPI_DESIGN.md`: 보유목록 가격의 나무 API 사용 및 종목조회 화면의 토스 데이터 소스와 미제공 지표를 명확히 했다.

### Changed (관심종목 대시보드 시세를 토스증권으로 전환)
- `kiwoom_fastapi/main.py`: `/kiwoom/api/watchlist/summary`의 현재가·3개월 고저·등락률 조회를 키움 `ka10001`/`ka10081`에서 토스 현재가·일봉 API로 전환했다. 토스 동기 호출은 `asyncio.to_thread()`로 분리하고 종목별 실패는 해당 행만 `0`으로 유지한다.
- `test_kiwoom_lifespan.py`: 키움 토큰을 호출하지 않는지, 토스 일봉으로 수익·등락률·고저가를 계산하는지, 종목별 실패 시 목록이 유지되는지 검증한다.
- `TOSS_OPENAPI_DESIGN.md`: 관심종목 요약의 토스 시세·65영업일 캔들 사용을 기록한다.

### Fixed (관리자 로그인 직후 다시 로그인 화면으로 돌아가는 현상)
- `kiwoom_fastapi/main.py`: 키움 증권사 토큰·WebSocket 인증 실패를 관리자 세션 `401`이 아닌 업스트림 오류 `502`로 반환하도록 정리했다. 관심종목 요약의 키움 인증 실패가 로그인 세션 만료로 오인되던 문제를 해결한다.
- `frontend/src/auth.tsx`: 모든 `401`에서 로그아웃하지 않고 관리자 인증 미들웨어가 반환한 `"로그인이 필요합니다."` 응답일 때만 로그인 화면으로 전환한다. 증권사 API 오류 응답은 현재 화면의 세션을 끊지 않는다.
- `test_kiwoom_lifespan.py`: 관심종목 요약의 키움 토큰 실패가 `502`로 유지되고 `401`을 흉내 내지 않는 회귀 테스트를 추가했다.

### Changed (국내종목 현재가 소스를 나무증권으로 전환)
- `namu_service.py`: 공식 나무 현재가 API(`/krstock/quote/v1/currentPrice`, `market_cd=KRX`)와 `Output_0.stck_prpr` 검증을 추가했다. 계좌 종목뿐 아니라 다른 증권사 보유 종목도 동일 시세로 조회한다.
- `kiwoom_fastapi/main.py`: 자산 요약·가격 일괄조회·스냅샷이 키움 `ka10001` 대신 나무 현재가 API를 사용하도록 전환하고, 동기 REST 호출은 `asyncio.to_thread()`로 분리했다. 기존 5분 캐시와 실패 시 `0`/`null` 동작은 유지한다.
- `test_namu_service.py`: 나무 현재가 요청 본문, 응답 파싱, 비정상 가격·종목코드 거부 회귀 테스트를 추가했다. `NAMU_OPENAPI_DESIGN.md`, `ASSET_DASHBOARD_DESIGN.md`의 시세 소스와 API 명세를 갱신했다.

## 2026-12-19

### Fixed (나무 매매이력: 체결일 오기록 수정 + 미결제 체결 보완)
- 원인: 나무 종합거래내역의 `trd_dt`·`ral_trd_dt`·`rgs_dt`는 모두 결제일(T+2)인데 체결일로 저장해 왔다. 또 결제 전 체결은 종합거래내역에 없어서, 보유잔고(14주)와 매매이력(10주)이 맞지 않았다(알지노믹스: 12/15 10주가 12/17로 기록, 12/17 1주·12/18 3주 누락).
- `trade_sync.py`: `convert_namu()`가 결제일을 체결일로 환산한다(중복 방지 키는 기존과 같음). `KR_MARKET_HOLIDAYS`에 2023~2025년을 추가했다(명절 전후 표본 9건을 체결 조회 API로 검증).
- `trade_sync.py`: 기존 나무 확정 건의 `trade_date`를 1회 환산하는 `migrate_namu_trade_dates()`를 추가했다. 신규 `app_migrations` 마커로 멱등하며, 수동 입력·토스 행은 바꾸지 않는다.
- `trade_sync.py`: 주식일별주문체결조회(`/krstock/inquiry/v1/dailyOrderExecution`, 조회 전용)로 결제되지 않은 체결일의 체결을 `나무 API (미결제)` 임시 건으로 적재한다. 확정 건 수량은 빼고, 결제되면 자동으로 대체된다. 체결 조회가 실패해도 확정 건 동기화는 계속한다. 응답에 `namu.unsettled` / `namu.unsettled_error`를 추가했다.
- 프론트 `frontend/src/api/index.ts`, `BrokerHoldingsList.tsx`: 동기화 응답의 `unsettled`/`unsettled_error`를 반영한다. 미결제 임시 건이 바뀌어도 매매이력을 다시 불러오고, 체결 조회 실패를 오류 목록에 표시한다.
- `test_trade_sync.py`: 날짜 환산, 미결제 일자 계산, 확정 수량 차감, 임시 건 대체·유지, 마이그레이션 멱등 테스트를 추가했다. 기존 픽스처는 결제일 기준으로 고쳤다. `NAMU_OPENAPI_DESIGN.md`의 실측 사항과 §10을 갱신했다.

### Fixed (나무 잔고 동기화 "응답 형식 오류" 502)
- `namu_service.py` `aggregate_items()`: 나무 잔고 응답에 잔고수량 0·미결제수량만 남은 행이 종목코드·종목명 빈 값으로 포함돼(2026-12-14부터 실측) 코드 검증에서 전체 동기화가 `502 잔고 응답 형식이 올바르지 않습니다`로 실패하던 문제 수정. 수량 0 행은 코드·이름·단가 검증 전에 건너뛴다(수량 형식 오류·수량>0인 빈 코드 행은 기존대로 거부).
- `test_namu_service.py`: 빈 코드 수량 0 행 스킵 및 동기화 성공 회귀 테스트 추가. `NAMU_OPENAPI_DESIGN.md` 실측 주의사항·검증 규칙 갱신.

## 2026-12-11

### Changed (나무 발급 이력에 서버 식별 표식 추가)
- `namu_service.py`, `frontend/src/pages/NamuTokenHistoryPage.tsx`: 이 서버의 신규 발급 이력에 `127.0.0.1` 식별 표식을 기록하고 기존 기록도 동일한 출처로 표시한다. 실제 공인 IP가 아닌 표식임을 명시하고 외부 발급은 추적하지 않는다.
- `test_namu_service.py`, `NAMU_OPENAPI_DESIGN.md`: 기존 JSON 호환성과 표식 저장을 검증하고 기록 범위를 설명한다.

### Added (나무 접근토큰 발급 이력 및 토스 거래대금 API 분석)
- `namu_service.py`, 프론트 사이드바·이력 화면: 이 서버에서 성공한 나무 토큰 발급 시각·계기를 `APP_DATA_DIR/namu_token_history.json`에 기록하고 인증된 메뉴에서 조회한다. 과거·외부 발급과 공인 IP는 확인할 수 없어 표시하지 않는다. 토큰·비밀값은 기록하지 않는다.
- `test_namu_service.py`: 발급·캐시·무효 토큰·파일 오류·인증 보호를 검증한다. `NAMU_OPENAPI_DESIGN.md` 및 `TOSS_OPENAPI_DESIGN.md`에 이력 범위와 토스 거래대금 랭킹 명세·제약을 기록한다.

### Added (보유종목 30분봉 120선 하회 리스트 추가)
- `kiwoom_fastapi/main.py`: `evaluate_below_30m_ma120()` 추가 및 `/kiwoom/api/screener/above-ma120` 확장 — 보유종목(`is_holding=True`)은 일봉 120선 여부와 무관하게 `ka10080`(30분봉)까지 조회해 30분봉 120선 하회 목록(`holdings_below_30m`)을 함께 반환(단일 스캔·캐시 공유, 관심전용 종목은 기존처럼 일봉 탈락 시 30분봉 생략).
- 프론트: `frontend/src/types/index.ts`, `frontend/src/components/AboveMa120List.tsx` — 공통 `ScreenerPanel`로 리팩터링하고 하단에 **보유종목 30분봉 120선 하회 종목** 리스트 추가(전체/토스/나무/미래 증권사 필터, 30분봉·일봉 이격률 정렬, 행 클릭 시 상단 차트·실시간 시세 이동).
- 테스트: `test_ma120_screener.py`에 30분봉 하회 판별 및 보유종목 30분봉 강제 평가 테스트 추가.

### Added (보유·관심종목 일봉 120일선 & 30분봉 120선 상회 종목 스크리너)
- `kiwoom_fastapi/main.py`: `GET /kiwoom/api/screener/above-ma120`(`?refresh=true`) 추가. DB `holdings`+`watchlist`의 중복 제거된 국내 6자리 종목을 수집(`collect_db_candidates`)해 키움 `ka10081`(일봉) 120일선 상회 종목만 `ka10080`(30분봉, 필요 시 `cont-yn` 연속조회) 120선을 추가 평가(`evaluate_above_ma120`). 5분 캐시 및 동시 요청 잠금 적용.
- 프론트: `frontend/src/types/index.ts`(`Ma120ScreenerItem`, `Ma120ScreenerResponse`), `frontend/src/api/index.ts`(`fetchAboveMa120`), `frontend/src/components/AboveMa120List.tsx` 신규(전체/보유/관심 필터, 컬럼 정렬, 괴리율 표시, 새로고침), `frontend/src/pages/TossPage.tsx` 하단에 배치해 행 클릭 시 해당 종목 차트·실시간 시세로 바로 이동.
- 테스트: `test_ma120_screener.py` 신규(순수 계산·후보 병합·연속조회·일봉 탈락 시 30분봉 생략·캐시/강제새로고침 mock 테스트).

### Changed (토스주식 차트를 키움주식 캔들 차트 구조로 통일)
- `frontend/src/components/KiwoomChart.tsx`: 키움 일봉(`ChartCandle[]`)과 토스 캔들(`TossCandle[]`)을 모두 처리할 수 있도록 확장. `interval`(`1d`/`1w`/`1M`/`30m`)·`onIntervalChange` 봉 단위 토글(일봉/주봉/월봉/30분봉), `currency`(KRW/USD 포맷·소수 이동평균), 다크/라이트 테마 대응 툴팁·캔들 색상, `embedded` 모드, `loading`/`error` 상태를 지원하고 X축 키를 고유 날짜/시각으로 분리해 주봉·월봉·30분봉 좌표 매칭을 보정.
- `frontend/src/pages/TossPage.tsx`: 기존 `StockPriceChart`(종가 선 + 볼린저밴드)를 제거하고 `KiwoomChart`(캔들스틱 + MA5/MA20/MA120 + 최고/최저 주석 + 거래량 + 일/주/월/30분봉 선택)로 교체. 국내 6자리 종목 조회 시 DB 매매이력(B/S 마커) 및 보유 평균단가선(`avgLines`)도 함께 표시하며, `RealtimePrice`에는 전일 대비 계산용 일봉 데이터를 별도 전달.
- `frontend/src/components/StockPriceChart.tsx`: 미사용으로 삭제.
- Docs: `TOSS_OPENAPI_DESIGN.md` §4 갱신.

## 2026-12-09

### Fixed (보안: API 전체 무인증 — 계좌 정보 노출·감시봇 원격 제어 가능)
- 외부 보안 점검에서 `/api/toss/holdings`, `/api/namu/status`, `/api/broker-trades/status`, `/api/stats` 가 누구에게나 응답하고, `/api/bot/*`(스탑 등록·승인·해제·긴급정지)까지 인증 없이 처리 단계에 도달함이 확인됨.
- `auth.py` 신규: 비밀번호 로그인(`POST /api/auth/login`, `/logout`, `GET /status`) + HMAC 서명 무상태 세션 쿠키(`HttpOnly`, `SameSite=Strict`, 기본 12시간, 비밀번호 변경 시 전 세션 무효). 순수 ASGI `AuthMiddleware` 가 HTTP·WebSocket 모두에서 `/api/*`·`/kiwoom/*` 를 **기본 차단**하고 부동산 조회 등 `PUBLIC_PATHS` 만 공개. `APP_PASSWORD` 미설정 시 503(fail-closed). 다른 Origin의 쓰기·WebSocket·로그인은 403. 로그인 실패 IP별 15분 5회 제한(429). 보호 응답 `Cache-Control: no-store`, 전 응답 `nosniff`/`X-Frame-Options: DENY`/`Referrer-Policy`, `APP_COOKIE_SECURE=1` 이면 쿠키 Secure + HSTS.
- `main.py`: 인증 라우터·미들웨어 등록(접속 기록 미들웨어 안쪽 → 거부 요청도 로그에 남음). `/docs`·`/redoc`·`/openapi.json` 기본 비활성(`ENABLE_API_DOCS=1` 에서만). IP·URL 로그가 담긴 `/api/stats` 는 보호하고, 사이드바용 공개 `/api/visitors`(방문자 수만) 추가.
- `Dockerfile`, `run.sh`: uvicorn `--no-server-header`.
- 프론트: `frontend/src/auth.tsx` 신규(AuthProvider, 401 감지 fetch 래퍼, 로그인 화면, `RequireAuth`). `App.tsx` 에서 키움·조건검색·토스·자산·통계 화면을 `RequireAuth` 로 감쌈. `AppShell.tsx` 는 로그인 전 개인 메뉴를 숨기고 "관리자 로그인"/"로그아웃" 항목 추가, 방문자 수는 `/api/visitors` 사용. `api/index.ts` 에 auth·visitors 함수 추가.
- 테스트: `test_auth.py` 신규(20건: 토큰 위조·만료, 401/503/403/429, WebSocket 차단, `main.app` 의 모든 `/api` 라우트 보호·문서 비활성 확인). `test_kiwoom_lifespan.py` 는 루트 앱 호출 전 로그인하도록 갱신.
- **배포 시 필수**: `.env` 에 `APP_PASSWORD`(권장: `APP_SESSION_SECRET` 도) 설정 후 재기동. 설정하지 않으면 개인 화면·봇 API가 잠김(부동산 조회는 정상).
- 남은 과제: HTTPS 미적용(평문 HTTP 8000). 리버스 프록시로 TLS 적용 후 `APP_COOKIE_SECURE=1` — README "인증·접근 제어" 참고.
- Docs: `README.md`("인증·접근 제어" 신설), `TRAILING_BOT_DESIGN.md`(§7-13, §8), `AGENTS.md`(테스트 명령·인증 규칙).

## 2026-12-02

### Fixed (토스 미결제 매매가 매매이력에 없음)
- 원인: 오늘 체결한 국내주식은 결제(T+2) 전까지 `settled=false`·`filledPrice=null`이라 `convert_toss`가 제외했고, 조회 `to`도 오늘까지라 예상 결제일이 미래인 미결제는 API가 반환하지 않았음(안랩 12/2 매도 사례).
- `trade_sync.py`: 미결제 건을 금액/수량 평균 단가로 적재(메모 `토스 API (미결제)`), `to`를 +10일로 확장. 동기화 때마다 미결제 임시 건을 삭제 후 재적재해 결제 확정 건으로 대체(중복 방지). 테스트 갱신.

### Fixed (토스 매매이력 날짜가 실제 체결일과 2영업일 어긋남)
- 원인: 토스 `/transactions`의 `transactionTime`(결제 완료 건)은 체결시각이 아니라 **결제 처리시각(T+2)** 인데 `trade_sync.convert_toss`가 이를 `trade_date`로 사용 → 11/26·11/27 매도가 11/30·12/1로 표시됨.
- `trade_sync.py`: `settlement_to_trade_date()`(주말·`KR_MARKET_HOLIDAYS` 제외 2영업일 전) 추가, `convert_toss`가 결제일에서 체결일을 환산. 휴장일 목록은 연 1회 갱신 필요.
- `test_trade_sync.py`: 환산 테스트 추가.
- Data: 기존 `toss:` 65건의 `trade_date`를 같은 규칙으로 일괄 보정(백업 `data/trades.db.bak_20261202_toss_date`). 하이브 매도는 11/26(5건)·11/27(5건), 매수는 11/23·11/24·11/25로 정정. 도커 이미지 재빌드·재기동.

## 2026-11-27

### Fixed (도커 빌드 실패 — 프론트 tsc 오류)
- `docker-run.sh` 실행 시 `npm run build`(tsc)가 `BrokerHoldingsList.tsx` 오류 6건으로 실패. 매매이력 동기화·정렬 기능 작업이 덜 끝난 상태였음: ① `api/index.ts`에 `syncBrokerTrades`가 없음, ② `NamuSyncResult`에 `watchlist_removed`가 없음, ③ 정렬용 `TableSortLabel`·`COLUMNS`·`sorted`·`handleSort`가 화면에 연결되지 않아 미사용 오류.
- `frontend/src/api/index.ts`: `NamuSyncResult.watchlist_removed?` 추가. `BrokerTradesSyncResult` 타입과 `syncBrokerTrades()`(`POST /api/broker-trades/sync`, 진행 중 요청 공유) 추가.
- `BrokerHoldingsList.tsx`: 헤더를 `COLUMNS` + `TableSortLabel`로 바꿔 컬럼 클릭 정렬 연결(같은 컬럼 재클릭 시 방향 전환, 시세 미수신 행은 항상 맨 아래). 본문은 `sorted` 사용. 합계 행은 정렬과 무관.
- `KiwoomPage.tsx`: `onSynced` 연결. 보유종목과 겹친 관심종목이 삭제되면 관심종목 표·코드를 다시 불러오고, 새 체결이 적재되면 현재 종목의 매매이력을 다시 불러옴. 콜백 참조가 바뀌면 동기화가 다시 돌기 때문에 현재 종목은 ref로 읽음.
- 검증: `npm run build` 통과. mock 테스트 93건 통과(`test_trade_sync` 포함). `AGENTS.md` mock 테스트 명령에 `test_trade_sync` 추가.

### Added (나무·토스 체결내역 → 매매이력 증분 동기화 + 보유종목의 관심종목 자동 제외)
- `trade_sync.py` 신규: `POST /api/broker-trades/sync`(5분 쓰로틀, 증권사별 독립 처리·실패 격리), `GET /api/broker-trades/status`. `order_no`의 `namu:`/`toss:` 키로 중복을 막음. `main.py`에 라우터 등록, `kiwoom_fastapi/main.py` 일일 스냅샷 전에도 실행(실패해도 스냅샷은 계속). 테스트 `test_trade_sync.py`. 설계 `NAMU_OPENAPI_DESIGN.md` §10 신설.
- `holdings_sync.py`: `remove_held_from_watchlist()`. 나무·토스 보유종목과 겹치는 관심종목을 동기화 트랜잭션 안에서 삭제하고, 응답에 `watchlist_removed`를 담음.
- `BrokerHoldingsList.tsx`: 보유 동기화 뒤 매매이력 동기화(④) 단계를 실행. 동기화 라벨에 매매이력 시각과 신규 건수 표시, 실패 시 경고.

## 2026-11-25

### Data (나무·토스 체결내역 → 매매이력 1,350건 적재)
- 보유 중인 나무 18종목 1,301건(2023-01~, NH 종합거래내역)·토스 7종목 49건(토스 거래내역 BUY/SELL, 미결제·취소 제외)을 `trades`에 적재. `account_name`=증권사명, `order_no`=`namu:`/`toss:` 고유키(중복 방지), 기존 수동 입력과 일치 건 없음. 관심종목 대시보드 계산에도 포함(B안). 적재 전 백업 `data/trades.db.bak_20261125_201944`(trades 79행). 되돌림: `order_no LIKE 'namu:%' OR 'toss:%'` 행 삭제. 상세 `NAMU_OPENAPI_DESIGN.md` §9.

### Fixed (나무 토큰 폐기 시 동기화 영구 실패)
- `namu_service.py` `call_namu`: NH는 토큰 재발급 시 기존 토큰을 폐기하고 무효 토큰에 401이 아닌 **HTTP 400 + `IGW40043`**을 반환 → 기존엔 재발급 없이 재시작 전까지 실패. 이제 401 또는 400+`IGW40043`이면 1회 재발급 후 재시도. 테스트 2건 추가(`test_namu_service.py`, 16건).
- NH 토큰 폐기 특성·종합거래내역 API를 `NAMU_OPENAPI_DESIGN.md` §2에 기록.

### Fixed (배포 후 이전 화면이 보이는 브라우저 캐시 문제)
- `main.py` `_serve_spa()`: SPA `index.html` 응답에 `Cache-Control: no-cache` 추가. 헤더가 없어 브라우저가 이전 `index.html`(이전 번들)을 휴리스틱 캐시해 신규 화면(보유종목 리스트)이 보이지 않을 수 있었음. 해시 파일명 번들(`/assets/*`)은 기존대로 캐시.

### Added (토스 국내 보유종목 DB 저장 + 보유종목 리스트 DB 우선/현재가 지연 로딩)
- `holdings_sync.py` 신규: 나무·토스 공용 mirror 동기화(`merge_positions`, `apply_holdings`, `sync_to_db`, `record_error`, `get_sync_state`). `namu_service.py`는 이 모듈을 사용하도록 정리(동작 동일).
- `toss_service.py`: `GET /api/toss/holdings` 성공 시마다 KRW 종목을 `holdings`(broker=`toss`)에 mirror 저장(`save_domestic_holdings`, 계좌 0건·형식 오류 시 DB 미변경, 저장 실패는 조회 응답에 영향 없음). `POST /api/toss/sync`(60초 쓰로틀), `GET /api/toss/status` 추가.
- `kiwoom_fastapi/main.py`: `POST /api/prices`(최대 10종목, 키움 현재가 5분 캐시, 캐시 미스만 0.3초 간격) 추가.
- `BrokerHoldingsList.tsx` 재작성: ① DB 목록 즉시 표시(평균단가·매입금액) → ② 나무·토스 동기화 백그라운드, 변경 시 재조회 → ③ 현재가 5종목씩 점진 표시(스켈레톤, 합계에 "시세 반영 n/m"). 평가금액은 나무·토스 모두 키움 현재가 기준. `api/index.ts`에 `syncTossHoldings`, `fetchPrices` 추가, `fetchHoldings` no-store.
- 테스트: `test_toss_service.py`에 DB 저장·안전장치·쓰로틀 4건 추가(임시 DB 사용), `test_namu_service.py`는 `holdings_sync.DB_PATH` 패치. `AGENTS.md` mock 테스트 명령에 `test_namu_service` 추가.
- 데이터: 작업 전 운영 DB 백업 `data/trades.db.bak_20261125_194508`(mirae 6, namuh 19, toss 1행). 배포 후 첫 토스 조회 시 수동 토스 행(SK하이닉스 1건)은 실계좌 값으로 교체됨.

### Docs (보유종목 리스트: DB 우선 표시 + 현재가 지연 로딩 설계)
- `WATCHLIST_DESIGN.md` "개선 설계" 절 추가: DB(`holdings`) 목록 즉시 표시 → 나무·토스 동기화 백그라운드 → 키움 현재가를 5종목씩 점진 표시. 신규 `POST /kiwoom/api/prices`, 토스 KRW 종목 `holdings`(toss) mirror 동기화(`POST /api/toss/sync`) 설계, mirror 로직 공통화.

### Added (종목 조회: 나무·토스 국내 보유종목 리스트 + 차트 평균단가선)
- `frontend/src/components/BrokerHoldingsList.tsx` 신규: 키움주식 → 종목 조회의 관심종목 대시보드 아래에 나무(동기화 후 DB·키움 현재가)·토스(실계좌 KRW) 보유종목 리스트(증권사 필터, 합계 행). 행 선택 시 기존 흐름으로 종목 정보·일봉 차트·매매이력 표시.
- `KiwoomChart.tsx`: `avgLines` prop 추가 — 보유 종목의 증권사별 평균단가를 점선(`ReferenceLine`)으로 표시, 차트 범위 밖이면 숨기고 범례에 표기. B/S 마커는 기존 매매이력 그대로.
- `KiwoomPage.tsx`: 보유종목 리스트 배치, 현재 조회 종목의 평균단가선 계산.
- `WATCHLIST_DESIGN.md`에 "증권사 보유종목 리스트" 절 추가.

### Added (나무증권 계좌 잔고 → holdings 자동 동기화)
- `namu_service.py` 신규: NH Open API로 `.env` `NAMU_Account_ID` 계좌의 국내주식 잔고를 조회해 `holdings`(broker=`namuh`)를 mirror 동기화(API 값으로 갱신·신규 추가·없는 종목 삭제). `POST /api/namu/sync`, `GET /api/namu/status`. 토큰 24h 메모리 캐시·401 1회 재발급, 호출 간격 1.1s·429 백오프, `rsp_cd` 정상코드(`00000`/`00218`/`00166`) 외 실패 처리, 연속조회 전부 수신 후에만 반영, 현금/융자 행 합산·가중평균 단가, 수량 0 제외, `Q580039`→`580039` 코드 정규화, 0건+평가금≠0이면 삭제 거부, 60초 쓰로틀, 결과/오류를 `broker_sync_state` 테이블에 기록. 계좌번호는 응답·로그에 노출하지 않음.
- `main.py`: `namu_router` 등록. `kiwoom_fastapi/main.py` `record_daily_snapshot()`: 스냅샷 전에 나무 동기화 시도(실패 시 기존 DB 내역 사용).
- 프론트: `api/index.ts` `syncNamuHoldings`(중복 요청 병합)·`NamuSyncError`. `AssetsPage`는 진입/새로고침 시 동기화 완료 후 요약 1회 조회. `HoldingsTable`은 나무 동기화 상태(시각·종목수·예수금·추가/갱신/삭제) 표시, 나무 행 수정/삭제 숨김("계좌 연동"). `HoldingEditDialog`는 API 사용 시 나무 선택지 제외. API 미설정(503)이면 수동 편집 유지. 평가금액은 기존대로 키움 현재가 기준.
- `test_namu_service.py` 신규(14건, mock). 실 API로 DB 복사본에 동기화해 검증(19종목: 변경 6, 삭제 2 — LS ELECTRIC·유일로보틱스).

### Data (동기화 전 DB 백업)
- `data/trades.db.bak_20261125_191501`(컨테이너 운영 DB, namuh 21행), `trades.db.bak_20261125_191501`(로컬) — SQLite backup API로 생성, integrity ok. 복원: 백업 파일을 `trades.db`로 복사.

### Docs (나무증권 Open API 연동 설계)
- `NAMU_OPENAPI_DESIGN.md` 신규: NH투자증권 Open API(토큰 `/oauth2/token`, 잔고 `/krstock/inquiry/v1/balance`)로 `.env`의 `NAMU_Account_ID` 계좌만 조회하고, 자산 조회 → 국내종목 진입 시 `holdings`(broker=`namuh`)를 API 결과로 동기화(mirror)하는 설계. 토큰 24h 캐시·호출 간격 1.1s·429 백오프, HTTP 200 + `rsp_cd` 오류 처리, 연속조회 전체 수신 후에만 반영(부분 삭제 방지), 현금/융자 행 합산·가중평균 단가, 60초 쓰로틀, `broker_sync_state` 테이블, 스냅샷 전 동기화, 나무 행 수동 편집 비활성 포함. 2026-11-25 실호출로 토큰·계좌목록·잔고 조회 확인.
- `ASSET_DASHBOARD_DESIGN.md` §2.2, `AGENTS.md` 설계 문서 목록에 링크 추가.

## 2026-11-11

### Docs (AGENTS.md 추가, changelog 자동 기록 규칙 명시)
- `AGENTS.md` 생성: 에이전트/기여자가 따르는 규칙. "코드·설계·설정 변경 시 `changelog.md`에 자동 기록"을 최우선 규칙(§0)으로 명시. 프로젝트 개요, 빌드·테스트 명령, 도커, 감시봇 안전 규칙, 코드 스타일·의존성 지침 포함.

### Changed (토스 30분봉: 최근 5거래일 페이지네이션 집계)
- 토스 candles API는 `1m`/`1d`만 제공하고 1회 최대 200개 제한이라, 30분봉이 당일 일부만 나오던 문제 수정. `get_candles`가 `nextBefore` 커서로 1분봉을 여러 페이지 수집(`_fetch_candles_pages`, 상한 12페이지) 후 30분 버킷으로 집계하고 **최근 5거래일**만 반환(`toss_service.py`). 주말/휴장은 고유 날짜 기준으로 자동 제외.

### Added (Trailing Stop 봇 — 국내 매도 보호, 실주문 자동 집행)
- 설계 `TRAILING_BOT_DESIGN.md`: 국내 보유종목 순수 손절(고점 대비 -15%, MARKET), 서버 조건주문(SINGLE SELL) 안전망 + 봇 modify 추적 + 급락 백업매도 하이브리드. peak는 최근 120일 고점, 등록 즉시 손절권이면 노티 후 승인(AWAITING_CONFIRM).
- 주문 모듈 `toss_trading.py`: 조건주문 생성/수정/취소, 백업 시장가 매도, 매도가능수량. `BOT_DRY_RUN` 기본 모의, clientOrderId 멱등키, 401 토큰 재발급 재시도.
- 엔진 `trailing_bot.py`: `trailing_stops` 테이블, 순수 상태머신(`evaluate_tick`/`compute_stop`), 등록/승인/거절/해제/긴급정지/tick 루프, 서킷브레이커, 정규장 세션 가드.
- 라우터 `bot_router.py`: `/api/bot/*`(등록/조회/pending-confirms/confirm/reject/cancel/halt/resume). `main.py` lifespan에 tick 루프 연결.
- 프론트: 감시종목 `/api/toss/watchlist`(안랩 default, 120일 고점 peak + -15% stop 호가단위 보정), `WatchStopList.tsx`에 봇 등록 다이얼로그·승인 대기 노티(웹페이지)·상태 뱃지·긴급정지. 토스 차트 봉 선택(30분/일/주/월봉), default 종목을 감시 리스트 첫 종목으로 동적 로드.
- 테스트: `test_toss_service`/`test_toss_trading`/`test_trailing_bot` (mock, 실 API 미사용).

### Changed (도커 단일 컨테이너 + 데이터 마이그레이션 보강)
- `requirements.txt` 버전 핀 고정 + `python-dotenv` 추가(kiwoom 모듈 사용), 미사용 jinja2 제거, pandas 2.2.3 호환 위해 python-dateutil 2.9.0.post0.
- `Dockerfile`: healthcheck(`/api/config` urllib) + 단일 워커(`--workers 1`). `docker-entrypoint.sh`: 마이그레이션 로그 보강(멱등 복사). `docker-compose.yml`: `BOT_DRY_RUN`/`BOT_TICK_INTERVAL` 환경변수. `main.py`: 앱 로거 INFO(봇 tick/서킷브레이커 가시성).

## 2026-11-06

### Changed / Added (자산조회 국내·해외 분리)
- 메뉴 `자산 조회` 하위에 `국내종목`(/assets), `해외종목`(/assets/overseas) 추가 (`AppShell.tsx`, `App.tsx`).
- 국내종목: 토스 보유종목 중 KRW 종목만 카드/표/합계에 반영. 추이·코스피 고점·월초 수익률 차트는 해외 포함 전체 자산 기준(안내 문구 표시). 오늘 추이 지점도 전체 실시간 값 사용.
- 해외종목(`OverseasAssetsPage.tsx`): 토스 USD 보유종목 목록(수량/매입가/현재가/매입·평가금액/손익/수익률, 원화 환산 평가금액), 합계 행, 컬럼 정렬, 총매입·평가·손익 카드. 환율은 현재 환율.

### Changed (월초 수익률 비교: 지수 시가 기준)
- KOSPI/S&P500/NASDAQ 수익률을 해당일 시가 기준으로 산정 (1/2 시가 = 0%, 휴장 시 다음 거래일 시가, '현재'는 최신 종가). 포트폴리오는 종가 평가금액 기준 유지. `_index_closes` → `_index_prices`.

### Changed (월초 수익률 비교: 기준일 통일)
- 포트폴리오와 지수 모두 1/2 종가를 0% 기준으로 통일 (기존: 포트폴리오 12/31, 지수 1/2). 이후 지점은 매월 1일 + 현재.

### Changed (월초 수익률 비교: 지수 산정 기준)
- KOSPI/S&P500/NASDAQ 수익률은 해당일 지수 가격 기준으로 산정 (1일이 휴장이면 다음 거래일 종가, 마지막 '현재'는 최신 종가). 내 수익률은 기존대로 평가금액 기준 유지.

### Changed (코스피 고점 비교 표에 연초 평가금액 추가)
- `PeakComparison` 표의 6/19 열 왼쪽에 1/2 종가 기준 평가금액 열 추가 (`startDate`).
- `value-at`이 토스 일봉 페이지네이션(`_toss_closes_since`)을 쓰도록 변경, 조회 가능 범위를 190일 → 700일로 확대.

### Added (월초 기준 수익률 비교 그래프)
- `GET /api/assets/monthly-returns`: 매월 1일(휴장 시 직전 종가)·현재 시점의 현재 보유종목 평가금액을 1월 1일 대비 수익률로 계산하고 KOSPI(^KS11)/S&P500(^GSPC)/NASDAQ(^IXIC) 지수 수익률과 함께 반환. 토스 일봉은 `before/nextBefore`로 페이지네이션, 지수는 Yahoo Finance 일봉 사용. 1시간 메모리 캐시.
- 1월 1일 시세가 없는(이후 상장) 종목은 전 기간에서 제외하고 목록으로 표시. 미국 종목은 현재 환율 고정 적용.
- 코스피 고점 비교 아래에 `MonthlyReturnChart` 추가.

### Fixed (토스 HTTP 429)
- 원인: 토스 계좌 API(`/accounts`, `/holdings`)는 초당 1회(X-RateLimit-Limit: 1) 제한인데, 자산조회 페이지가 `/api/toss/holdings`와 `value-at`(내부에서 보유종목 재조회)를 동시에 호출해 초과.
- 수정: `get_toss_data`가 429 수신 시 `Retry-After`만큼 대기 후 최대 3회 재시도 (`toss_service.py`). 동시 3건 조회 정상 확인.

### Added (코스피 고점 대비 자산 비교)
- `GET /api/assets/value-at?date=YYYY-MM-DD`: 현재 보유종목을 해당일(이전 최근 거래일) 종가로 평가한 증권사별/전체 금액 (토스 일봉, 최대 190일 전). `_collect_positions()`를 재계산 로직과 공유.
- 자산조회 누적자산추이 아래에 `PeakComparison` 추가: 2026-06-19 평가금액 vs 현재 평가금액, 손익금액/손익률 (증권사별 + 전체).

### Fixed / Changed (자산조회 합계 일치, 카드 정보)
- 전체 합계(상단)와 누적자산추이 총계 불일치 수정: 추이 차트의 오늘 지점을 상단 합계와 동일한 실시간 값으로 대체 (`AssetsPage.tsx` `displayTrend`). 오늘 스냅샷도 재기록.
- 증권사/전체 합계 카드에 총매입금액 표시, 평가손익 옆에 수익률(%) 표시 (`BrokerSummaryCards.tsx`).

### Data (나무증권 보유종목 보강)
- 스크린샷 기준 수량/매입가 수정: 삼성전기 8주, HD현대일렉트릭 22주, 효성중공업 2,398,167원, 두산에너빌리티 89,021원, 한화에어로스페이스 847,557원.
- 스크린샷 기준 누락 12종목을 나무증권에 추가 (KODEX 레버리지, TIGER SK하이닉스단일종목레버리지, 한진칼, 삼천리, 유일로보틱스, LS ELECTRIC, KB 레버리지 KOSPI 200 ETN, 에스앤디, 보라티알, 한세엠케이, 대한제당우, 삼성전기우). 코드는 토스 검색으로 확인.

### Changed (종목 추가 검색을 토스 API로)
- 자산조회 "종목 추가" 다이얼로그의 종목명 검색이 키움 대신 토스 `/api/toss/search`를 사용 (`HoldingEditDialog.tsx`). 키움에서 조회되지 않던 "TIGER SK하이닉스단일종목레버리지"(0195S0) 등 검색 가능.
- `/api/toss/search`에 `scope=all|kr` 파라미터 추가 (kr: KOSPI/KOSDAQ/KR_ETC만). 보유종목은 국내 종목만 대상이므로 `kr` 사용.
- 현재가는 기존대로 키움 시세 사용 (0195S0 조회 확인).

### Added (토스 실시간 시세)
- **웹소켓 실시간 체결가**: 토스 `wss://openapi-ws.tossinvest.com/ws/v1`(체결 `trade:kr|us`)를 서버가 대신 연결하고, 브라우저는 `WS /api/toss/ws/trades/{kr|us}/{symbol}`로 수신 ([toss_realtime.py](./toss_realtime.py))
  - 토큰·허용 IP 인증이 필요한 헤더 방식이라 브라우저 직접 연결 대신 서버 프록시 사용 (토큰 비노출)
  - 계정당 동시 연결 2개 제한 대응: 업스트림 연결 1개를 모든 클라이언트가 공유(`TradeHub`), 구독 선언은 현재 종목 전체를 full-replace로 재선언
  - 60초 `PING`, 끊김 시 지수 백오프 재연결, 클라이언트가 없으면 연결 종료
- 토스주식 화면의 종목 정보와 차트 사이에 **실시간 시세** 섹션(`RealtimePrice`): 현재 체결가, 전일 종가 대비 등락, 최근 체결 10건, 연결 상태 표시
- `vite.config.ts` 개발 프록시에 `/api` 웹소켓(`ws: true`) 추가

### Added (토스주식 화면)
- **종목명 검색**: `GET /api/toss/search?q=` — 토스 `/api/v1/stocks/all`(국내·미국 7개 시장)을 하루 1회 조회해 메모리 + `data/toss_stocks.json`에 캐시, 429(호출 제한) 시 재시도. 이름 일치/접두/포함 순 정렬. 화면의 종목 코드 입력을 종목명·코드 자동완성(Autocomplete)으로 교체
- **차트**: `GET /api/toss/stocks/{symbol}/candles`(일봉 200개) + 종목 정보 아래 `StockPriceChart` — 종가, 5/20/60일선, 볼린저밴드(20일, ±2σ, 최근 120거래일 표시)

### Changed (자산 추이 재계산)
- 일별 증권사별/누적 자산 추이를 **현재 보유종목 수량 × 과거 일별 종가** 기준으로 재계산 (`_rebuild_history_sync`, `POST /api/assets/rebuild-history?days=30`, days 최대 190)
  - 종가는 토스 일봉(`/api/v1/candles`, interval=1d) 사용: 국내·미국(USD) 종목 모두 조회, 미국 종목은 현재 USD/KRW 환율로 환산하고 국내 거래일 기준 직전 종가를 사용
  - 매수금액은 현재 보유 기준 고정값. 해당 기간의 기존 `asset_snapshots`는 삭제 후 대체
  - 토스는 실계좌 보유종목, 미래에셋/나무는 `holdings` 사용 (토스 조회 실패 시 수동 내역)
  - 2026-10-12 ~ 2026-11-06 (20거래일) 재계산 완료. 이후 매일 15:40 스냅샷은 기존대로 그날 보유 기준으로 누적

### Fixed
- 일별 자산 스냅샷(`record_daily_snapshot`)의 토스 금액을 수동 등록(3주) 대신 **토스 실계좌 조회 합계**(`total_eval_krw`/`total_buy_krw`)로 기록. 조회 실패 시 수동 내역으로 대체하고 경고 로그 기록
- 2026-11-06 토스 스냅샷 재기록 (3,396,000 → 34,100,075원). 이전 날짜는 토스 이력 조회 수단이 없어 기존 값 유지

### Changed (추가 수정)
- 보유 종목 표(`HoldingsTable.tsx`): 하단 **합계 행**(매수금액·평가금액·평가손익·수익률, 원화 환산) 추가. 증권사 필터(전체/미래에셋/나무/토스)에 따라 합계가 갱신됨
- 보유 종목 표: 증권사·종목명·수량·매수가·현재가·평가금액·평가손익·수익률 **컬럼 정렬** 추가 (토스 실계좌 행도 원화 환산 기준으로 함께 정렬)
- 데이터: `TIGER 반도체TOP10레버리지`(488080) 보유를 미래에셋 → 나무증권으로 이동 (`trades.db` `holdings` id=9, `broker='namuh'`)
- `TossHolding.marketValue` 타입에 `purchaseAmount` 추가

### Added
- **토스증권 Open API 연동** ([toss_service.py](./toss_service.py), 설계: [TOSS_OPENAPI_DESIGN.md](./TOSS_OPENAPI_DESIGN.md))
  - OAuth2 client_credentials 토큰 발급/캐시/401 1회 재시도
  - `GET /api/toss/holdings`: 계좌별 보유종목 조회, USD→KRW 환산 합계(Decimal), 계좌번호 비노출
  - `GET /api/toss/stocks/{symbol}`: 종목 정보·현재가 조회
  - API 명세 [toss_api.json](./toss_api.json), 테스트 [test_toss_service.py](./test_toss_service.py), 실서버 점검 [test_toss_api.py](./test_toss_api.py)
- **자산 조회 대시보드** (설계: [ASSET_DASHBOARD_DESIGN.md](./ASSET_DASHBOARD_DESIGN.md))
  - 키움 FastAPI(`kiwoom_fastapi/main.py`): `/api/holdings` CRUD, `/api/assets/summary`, `/api/assets/trend`, `/api/assets/snapshot`
  - 평일 15:40 KST 일별 자산 스냅샷 스케줄러(누락 시 기동 후 보충)
  - 프론트: `AssetsPage`, `TossPage`, `BrokerSummaryCards`, `HoldingsTable`, `HoldingEditDialog`, `AssetTrendChart`, `CumulativeAssetChart`
  - 사이드바에 `자산 조회`(`/assets`), `토스주식`(`/toss`) 메뉴 및 라우트 추가
- 앱 수명주기 오프라인 테스트 `test_kiwoom_lifespan.py`

### Changed
- [main.py](./main.py): `lifespan` 도입(키움 앱 lifespan 명시 호출), `toss_router` 등록
- 초기화 순서: SQLite 테이블 생성 → 키움 토큰 발급 시도 → 스냅샷 스케줄러 시작. DB 초기화 실패 시 기동 중단, 토큰 오류는 기록 후 계속
- 토스 실계좌 조회 성공 시 보유 표/요약의 수동 토스 내역을 실제 내역으로 대체 (수동 등록 데이터는 변경하지 않음)
- 관심종목 테이블(`WatchlistTable.tsx`): 종목명·3M 고/저가·매수/매도가·잔여 주식·고가대비↓·저가대비↑ 컬럼 정렬 추가, 결측값은 항상 뒤로 정렬
- 프론트 API 클라이언트(`api/index.ts`, `types/index.ts`)에 자산/토스 타입·함수 추가 (`fetchTossHoldings`는 중복 요청 병합)

### Docs
- README: 수명주기, 단일 워커 제약, `APP_DATA_DIR`, 토스 보유종목 보안 주의, 오프라인 테스트 실행법 추가
- 신규: TOSS_OPENAPI_DESIGN.md, ASSET_DASHBOARD_DESIGN.md, changelog.md
