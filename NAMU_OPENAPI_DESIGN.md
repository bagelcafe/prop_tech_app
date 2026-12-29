# 나무증권(NH투자증권) Open API 연동 설계

## 1. 개요

NH투자증권 Open API(`https://api.nhplug.com:8443`, 가이드: nhplug.com → API가이드)를 연동하여, 사이드바 **자산 조회 → 국내종목** 진입 시 지정된 나무증권 계좌의 **보유 종목을 서버 DB(`holdings`, `broker='namuh'`)와 동기화**한 뒤 자산 요약을 보여준다. [ASSET_DASHBOARD_DESIGN.md](./ASSET_DASHBOARD_DESIGN.md)의 나무증권 수동 입력을 API 자동 동기화로 대체한다.

토스([TOSS_OPENAPI_DESIGN.md](./TOSS_OPENAPI_DESIGN.md))는 프론트가 실계좌 값을 받아 요약을 **덮어쓰는** 방식이지만, 나무는 **DB에 반영(동기화)** 하는 방식을 택한다.

| 비교 | 토스 | 나무 (본 설계) |
|------|------|----------------|
| 반영 방식 | 프론트에서 실시간 조회 후 요약 덮어쓰기 | 서버가 `holdings`(namuh) 테이블을 API 결과로 교체 |
| 현재가 | 토스 평가금액 | 나무 현재가 API(`_fetch_current_price` → `fetch_current_price`) |
| 추이/스냅샷/히스토리 재구성 | 별도 분기 필요 | `holdings` 기반 기존 로직 그대로 동작 |

- 백엔드: `namu_service.py` (신규) — `APIRouter(prefix="/api/namu")`, `main.py`에서 `include_router`. mirror 반영·상태 기록은 토스와 공유하는 `holdings_sync.py`
- 프론트엔드: `frontend/src/api/index.ts`(`syncNamuHoldings`), `AssetsPage.tsx`, `HoldingsTable.tsx`, `HoldingEditDialog.tsx`
- 테스트: `test_namu_service.py` (단위, mock)

## 2. 사용 API (2026-11-25 실호출로 확인)

| 용도 | 메서드·경로 | TR | 비고 |
|------|-------------|----|------|
| 접근토큰 발급 | `POST /oauth2/token` | token | form: `appkey`, `appsecretkey`, `grant_type=client_credentials`, `scope=oob`. 유효 24h(`expires_in=86400`). 초당 1건. **만료 전 재발급 금지** |
| 계좌목록 | `POST /n2/acctinfo` | acctInfo | 운영 동기화에서는 미사용 (계좌는 `.env`로 고정). 진단용 |
| 국내주식 잔고 | `POST /krstock/inquiry/v1/balance` | SCIOT983691 (HTS 8201) | 초당 5건. 연속조회 헤더 `cts`/`cts_flag` |
| 국내주식 현재가 | `POST /krstock/quote/v1/currentPrice` | 시세 현재가 | 요청 `Input_0.iem_cd`, `market_cd=KRX`; 응답 `Output_0.stck_prpr` |

공통 헤더: `Content-Type: application/json;charset=utf-8`, `Authorization: Bearer <token>`.

잔고 요청 본문 (고정값):

```json
{ "Input_0": { "act_no": "<NAMU_Account_ID>", "bnc_bse_cd": "1", "ltg_aot_dit_cd": "9",
               "aet_bse": "2", "qut_dit_cd": "UNT", "aly_qut_cd": "2" } }
```

- `bnc_bse_cd=1` 체결기준 총평가, `ltg_aot_dit_cd=9` 상장폐지 포함 전체, `aet_bse=2` 총자산, `qut_dit_cd=UNT` 통합시세(KRX+NXT), `aly_qut_cd=2` 정규장+정규장외.

응답 사용 필드:

| 구분 | 필드 | 의미 |
|------|------|------|
| `Output_0` (계좌 요약) | `dca` | 예수금 |
| | `tot_aet_amt` / `tot_byn_amt` / `tot_eal_amt` / `tot_eal_pls` / `pft_rt` | 총자산 / 총매수 / 총평가 / 평가손익 / 수익률 |
| `Output_1[]` (종목) | `iem_cd`, `iem_nm` | 종목코드(`005930`, `0195S0`, `Q580039` 등), 종목명 |
| | `tp_cd_nm` | 잔고유형(현금, 유통융자 …) — **같은 종목이 유형별로 여러 행** 가능 |
| | `rsdl_qty` | 잔고수량(소수 표기 `39.000000`) |
| | `phs_pr` | 매입단가 |
| | `now_pr`, `eal_amt`, `eal_pls_amt`, `pft_rt` | 현재가, 평가금액, 평가손익, 수익률 (참고용) |

현재가 조회는 잔고 계좌와 무관하게 종목코드별로 호출하며 `market_cd=KRX`를 사용한다. 응답
`Output_0.stck_prpr`은 양의 정수여야 하고, 실패 시 종목 현재가는 `null`/요약 계산용 `0`으로
처리한다. 앱은 기존 5분 메모리 캐시를 유지하며 블로킹 REST 호출은 비동기 요청 루프 밖에서
실행한다.

실측 주의사항:
- 오류도 **HTTP 200 + `rsp_cd`** 로 온다(예: `11165 계좌번호를 잘못 입력하셨습니다`). HTTP 코드만으로 성공 판단 금지.
- 정상 코드는 `00000`(조회 완료), `00218`(연속조회 데이터 남음, `cts_flag=Y`), `00166`(연속조회 마지막 페이지 완료) 세 가지이며 그 외는 실패로 처리한다. 잔고는 **10건 단위로 페이지가 나뉜다**.
- 계좌 요약(`Output_0`)의 합계(`tot_eal_amt` 등)는 **마지막 페이지에만** 채워지고 앞 페이지는 0이다 → 마지막 페이지 요약을 사용한다.
- ETN 종목코드는 `Q580039`처럼 7자리 영문 접두로 온다 → 앞 1자를 떼어 `580039`로 저장한다(키움 `normalize_stock_code`·기존 DB와 동일 규칙, 키움 현재가 조회도 6자리로 정상 동작).
- 호출 한도 초과는 `HTTP 429`, `rsp_cd=IGW42902`.
- 당일 전량 매도 종목이 `rsdl_qty=0`으로 포함된다 → 동기화 대상에서 제외.
- `rsdl_qty=0`이고 미결제수량(`ny_stl_qty`)만 남은 행이 **`iem_cd`·`iem_nm` 빈 값**으로 올 수 있다(2026-12-14~ 실측) → 코드·이름 검증 전에 건너뛴다.
- 계좌목록의 `acct_type=03` 계좌는 국내주식 잔고 조회 불가(`11165`). 운영 대상은 `acct_type=01`인 지정 계좌 1개.
- **토큰을 재발급하면 기존 토큰은 폐기된다.** 폐기·무효 토큰은 401이 아니라 **HTTP 400 + `rsp_cd=IGW40043`**("유효하지 않은 token 입니다")으로 온다 → 401과 동일하게 1회 재발급 후 재시도한다. 운영 앱 외부(스크립트 등)에서 토큰을 발급하면 앱 토큰이 무효화되므로 주의.
- 종합거래내역(`POST /common/inquiry/v1/totalTransaction`, TR `SCIOT920011`, HTS 8203, 결제기준): `iem_llf_cd=01`(주식) + `act_trd_dtl_cd=03`(매매)으로 매매만 조회. 1년 범위 1회 요청 가능(연속조회 `cts`), 적요 `sps_cd_krl_anm` = 코스피/KOSDAQ/ETN + 매수/매도. 2026-11-25 매매내역 import에 사용(§9).
  - **`trd_dt`·`ral_trd_dt`·`rgs_dt`는 모두 결제일(T+2)이다**(2026-12-19 실측: 1년치 1,869행 세 값 동일, 주식일별주문체결조회의 12/15·12/16 체결이 12/17·12/18 행과 수량·단가까지 일치). 이름과 달리 `ral_trd_dt`도 체결일이 아니다 → 영업일 2일 전으로 환산해 체결일로 저장한다.
  - **결제 전 체결은 나오지 않는다** → 주식일별주문체결조회로 보완(§10).
- 주식일별주문체결조회(`POST /krstock/inquiry/v1/dailyOrderExecution`, 조회 전용): 요청 `orr_dt`(주문일 1일), `orr_mkt_cd=00`(전체), `ost_cns_dit=1`(체결분). 응답 `Output_0[]` 주문별 `iem_cd`·`iem_nm`·`sby_dit_cd_nm`(현금매수/현금매도 등)·`tot_cns_qty`(총체결수량)·`cns_avg_uit_pr`·`cns_amt`. 체결이 없으면 블록이 없을 수 있다. 주말(휴장일) 조회는 `rsp_cd=11512`로 실패한다(실측) → 영업일만 조회. 과거 날짜(2024년)도 조회된다.

## 3. 환경변수

| 키 | 용도 |
|----|------|
| `NAMU_APP_KEY` | 고객 AppKey |
| `NAMU_APP_SECRET` | 고객 AppSecretKey |
| `NAMU_Account_ID` | 동기화 대상 계좌번호(11자리). **이 계좌만 조회한다** |

- 값은 따옴표·공백 제거 후 사용(토스와 동일). 계좌번호는 `^\d{11}$` 검증, 실패 시 `503`.
- 셋 중 하나라도 없으면 동기화 비활성(`503`, "나무증권 API 설정 없음") — 기존 DB 내역으로 화면 표시.

## 4. 백엔드 설계 (`namu_service.py`)

### 4.1. 토큰 관리

- 프로세스 메모리 캐시 + `threading.Lock` (토스 `get_token`과 동일 패턴), 만료 60초 전까지 유효.
- `401` 수신 시 `previous_token`과 다른 새 토큰으로 **1회만** 재시도.
- 문서상 "만료 전 재발급 금지"이므로, 재기동이 아닌 한 24h 내 재발급하지 않는다. 컨테이너 재기동 시에는 1회 재발급된다(허용).
- 토큰은 디스크·로그·응답에 남기지 않는다.
- 접근토큰 발급 성공 시각(KST)과 계기(최초/재시작 후, 캐시 만료, 기존 토큰 무효)를 `APP_DATA_DIR/namu_token_history.json`에 기록한다. 로컬 기본 위치는 프로젝트 루트이며 Docker는 `/app/data` 볼륨이다. 파일은 원자적으로 교체하고 토큰·인증정보는 저장하지 않는다. 저장 실패는 로그와 500으로 알리되 발급된 토큰은 메모리에 유지해 불필요한 재발급을 막는다.
- 로그인 후 사이드바 **나무 토큰 발급 이력**에서 최신순 조회한다(`GET /api/namu/token-history`, 인증 필수, no-store). 이 기능 도입 후 이 서버에서 정상 응답을 확인한 발급만 포함하며 과거·외부 프로그램의 발급은 알 수 없다. 신규 기록의 `origin`은 이 서버에서 기록했다는 식별 표식 `127.0.0.1`이며 실제 네트워크 주소가 아니다. 해당 필드가 없는 기존 기록도 이 서버 발급 기록이다. 발급 공인 IP `ip`는 확인 수단이 없어 `null`(미확인)이다. 조회 자체는 토큰을 발급하지 않는다.

### 4.2. 호출 래퍼 `call_namu(path, body, extra_headers)`

- `requests.post`, `timeout=15`.
- 호출 간 최소 간격 **1.1초**(모듈 전역 `_last_call_at` + Lock) — 실측 시 연속 호출 5회째에서 429 발생.
- `429`는 최대 3회, 1→2→4초 백오프 후 재시도.
- 응답 JSON에 `rsp_cd`가 있고 정상 코드(`00000`/`00218`/`00166`)가 아니면 실패. 체결조회 실패 시 검증된 주문일·HTTP 상태·응답 코드와 `rsp_msg`에 포함된 허용 단어만 `나무 체결조회 진단` 로그에 남긴다. 단어는 맥락·부정 의미를 완전히 전달하지 못하므로 원문이나 확정 원인이 아니다. 계좌번호·토큰·요청/응답 본문·응답 메시지 원문은 기록하지 않는다.
- 오류 매핑: 인증정보 미설정 `503` / 토큰 발급 실패·연결 실패·형식 오류·`rsp_cd` 오류 `502` / 재시도 후에도 429면 `429`. 응답 `detail`에는 일반 메시지만 노출.

### 4.3. 잔고 조회 `fetch_balance() -> NamuBalance`

1. `cts_flag=Y`인 동안 응답 헤더의 `cts`를 실어 연속조회(최대 20페이지, 초과 시 `502`).
2. **모든 페이지를 받은 뒤에만** 결과를 확정한다. 중간 페이지 실패 시 전체 실패(부분 결과로 DB를 지우지 않기 위함).
3. 검증 (하나라도 실패하면 전체 `502`, 부분 반영 금지). 단 `rsdl_qty`가 0인 행은 수량 형식만 확인하고 아래 코드·이름·단가 검증 없이 제외한다(빈 코드 행 대응):
   - `iem_cd`: 7자리이고 첫 글자가 영문이면 앞 1자 제거 후 `^[A-Z0-9]{6}$` (예: `005930`, `0195S0`, `Q580039`→`580039`), `iem_nm`: 비어 있지 않은 문자열.
   - `rsdl_qty`, `phs_pr`: `Decimal` 변환 가능, 유한, 0 이상. 수량은 정수(`qty == qty.to_integral_value()`).
4. 수량 0인 행은 제외한다.
5. **종목코드 기준 합산**: 잔고유형(현금/융자)별 행을 합친다. 수량은 합하고, 매입단가는 `Σ(qty×phs_pr) / Σqty`로 가중평균한다(`Decimal`, 소수 2자리 반올림).
6. `Output_0` 요약(예수금, 총평가 등)은 `Decimal`로 보관한다(동기화 상태 기록용).

### 4.4. DB 동기화 `sync_holdings()`

한 트랜잭션에서 `broker='namuh'` 행을 API 결과로 **교체(mirror)** 한다.

```
API 종목 집합 A, DB(namuh) 종목 집합 D
- A에 있음  → UPSERT (stock_name, quantity, avg_buy_price, updated_at)   ※ 기존 UNIQUE(broker, stock_code) 활용
- D에만 있음 → DELETE (매도 완료 또는 수동 입력분)
```

- API 결과가 **0건**이고 DB에 namuh 행이 있으면, 일시 오류로 전량 삭제되는 것을 막기 위해 `Output_0.tot_eal_amt == 0`(계좌 평가금 0)이 확인될 때만 삭제한다. 아니면 `502`.
- 동기화 결과는 신규 테이블 `broker_sync_state`에 기록한다(`namu_service.init_db()`가 동기화·상태 조회 시 `CREATE TABLE IF NOT EXISTS`로 생성, 기존 데이터 보존):

```sql
CREATE TABLE IF NOT EXISTS broker_sync_state (
    broker        TEXT PRIMARY KEY,      -- 'namuh'
    synced_at     TEXT NOT NULL,         -- 마지막 성공 시각 (KST, YYYY-MM-DD HH:MM:SS)
    item_count    INTEGER NOT NULL,
    cash_amount   INTEGER NOT NULL,      -- 예수금 dca
    eval_amount   INTEGER NOT NULL,      -- tot_eal_amt (참고용)
    buy_amount    INTEGER NOT NULL,      -- tot_byn_amt (참고용)
    last_error    TEXT,                  -- 마지막 실패 메시지 (일반 메시지만)
    last_error_at TEXT
);
```

- 동시 동기화 방지: 모듈 `threading.Lock`. 뒤 요청은 앞 동기화 완료를 기다린 뒤 쓰로틀에 걸려 그 결과(`cached: true`)를 받는다.
- **서버측 쓰로틀**: 마지막 성공 후 **60초 이내** 재요청은 API를 호출하지 않고 직전 결과를 `cached: true`로 반환한다(화면 새로고침 연타·다중 탭 대비).
- 기존 마이그레이션 데이터: 첫 동기화 시 수동 입력된 namuh 행은 API 값으로 덮어쓰거나 삭제된다. 실행 전 `trades.db` 백업 절차를 §7에 둔다.

### 4.5. 엔드포인트

| 메서드·경로 | 설명 |
|-------------|------|
| `POST /api/namu/sync` | 잔고 조회 → DB 동기화. 응답 `Cache-Control: no-store` |
| `GET /api/namu/status` | `{configured, state}` — 설정 여부와 `broker_sync_state` 행(마지막 동기화 시각·건수·예수금·마지막 오류). 외부 호출 없음 |

`POST /api/namu/sync` 응답:

```json
{
  "synced_at": "2026-11-25 14:02:11",
  "cached": false,
  "item_count": 19,
  "added": 1, "updated": 18, "removed": 2,
  "cash_amount": 2182336,
  "eval_amount": 65192810,
  "buy_amount": 127355340
}
```

- 계좌번호는 어떤 응답에도 포함하지 않는다(테스트로 보장).
- 실패 시 DB는 변경하지 않고 `broker_sync_state.last_error`만 갱신한다.

### 4.6. 일별 스냅샷 연동

`record_daily_snapshot()`(평일 15:40 KST) 시작 시 `sync_holdings()`를 먼저 호출(`asyncio.to_thread`)한다. 실패하면 경고 로그만 남기고 기존 DB 내역으로 스냅샷을 기록한다(토스 처리와 동일한 폴백).

## 5. 프론트엔드 설계

### 5.1. 진입 흐름 (자산 조회 → 국내종목, `AssetsPage.tsx`)

```
마운트 / 새로고침 버튼
  ├─ loadTossHoldings()                    (기존, 병렬)
  ├─ loadTrend()                           (기존, 병렬)
  └─ syncNamuHoldings()  ──성공/실패 무관──▶ loadSummary()
                         └─ 실패 시 namuError 표시, 기존 DB 내역으로 요약
```

- 요약(`/api/assets/summary`)은 종목별 현재가 조회 때문에 느리므로, **동기화 완료 후 1회만** 호출한다(동기화 전후 이중 호출 금지).
- 동기화 소요는 1~3초(토큰 캐시 시 잔고 1~2회 호출).
- `syncNamuHoldings()`는 `fetchTossHoldings`처럼 진행 중인 요청 Promise를 공유해 중복 호출을 합친다.

### 5.2. 표시

- `HoldingsTable`: 나무 필터/전체 보기 하단에 상태 라인을 표시한다. 예: "나무증권 계좌와 동기화됨 (14:02, 19종목, 예수금 2,182,336원)". 실패 시 `Alert severity="warning"`으로 "나무증권 동기화 실패 — 마지막 동기화(…) 기준 내역 표시"를 보여준다.
- 나무 행은 API가 원본이므로 **수정/삭제 버튼을 숨긴다**(다음 동기화에서 덮어써지므로).
- `HoldingEditDialog`: 증권사 선택지에서 나무를 제외한다(미래에셋·토스만 수동 입력).
- 설정 미비(`503`)면 경고 대신 정보성 문구 "나무증권 API 미설정 — 수동 내역 표시"를 보여주고, 이 경우에는 수정/삭제를 다시 허용한다.

### 5.3. 타입 (`api/index.ts`)

```ts
export interface NamuSyncResult {
  synced_at: string; cached: boolean; item_count: number
  added: number; updated: number; removed: number
  cash_amount: number; eval_amount: number; buy_amount: number
}
export async function syncNamuHoldings(): Promise<NamuSyncResult>  // POST /api/namu/sync
```

## 6. 보안·운영

- `NAMU_APP_KEY`, `NAMU_APP_SECRET`, `NAMU_Account_ID`는 `.env`로만 관리한다(커밋 금지). 도커는 기존 `env_file`로 주입한다.
- 토큰·시크릿·계좌번호는 로그·응답에 남기지 않는다. 디버그가 필요하면 계좌를 마스킹(`203******80`)한다.
- 본 연동은 **조회 전용**이다. 주문 API(`/krstock/order/...`)는 사용하지 않으며, 감시봇과 연결하지 않는다.
- 단일 인스턴스(`--workers 1`) 전제에서 메모리 토큰·쓰로틀이 유효하다.

## 7. 도입 절차

1. `trades.db` 백업: `cp trades.db trades.db.bak-YYYYMMDD` (도커는 `$APP_DATA_DIR`).
2. 배포 후 `POST /api/namu/sync` 1회 → `added/updated/removed` 확인. 수동 입력분과의 차이(제거 종목)를 검토한다.
3. 문제 시 백업 파일로 복원한다(되돌림 가능).

## 8. 테스트 (`test_namu_service.py`, mock)

`python3 -m unittest test_namu_service`

- 토큰 캐시 재사용, 401 시 1회 재발급, 429 백오프 재시도.
- `rsp_cd`≠`00000`(HTTP 200) → 502, DB 미변경.
- 연속조회(`cts_flag=Y`, `00218`→`00166`) 페이지 병합, 중간 페이지 실패 시 DB 미변경.
- 동일 종목 현금+융자 행 합산 및 가중평균 단가, 수량 0 제외, `Q580039`→`580039` 정규화.
- 잘못된 코드·음수·NaN·비정수 수량 → 502, DB 미변경.
- mirror 동기화: 추가/갱신/삭제 건수, 다른 broker(mirae/toss) 행 불변.
- 0건 응답 + 평가금 ≠ 0 → 삭제 거부.
- 60초 쓰로틀(`cached: true`), 응답에 계좌번호 미포함, 환경변수 미설정 → 503.

## 9. 매매내역 import (2026-11-25, 1회성)

보유종목 차트 B/S 마커·매매이력 표시를 위해 나무(종합거래내역)·토스(`/api/v1/transactions`, BUY/SELL) 체결을 `trades`에 1회 적재했다(스크립트는 저장소 외부, 추후 자동 동기화 기능으로 대체 예정).

- 대상: 적재 시점 보유 중인 나무·토스 국내 종목의 매수·매도. 토스 미결제(체결가 null)·취소 제외. 나무 2023-01-01~, 토스 전체 기간.
- 행 형식: `account_name`=`나무증권`/`토스증권`, `order_no`=`namu:<hash>`/`toss:<hash>`(재적재 시 중복 방지 키), `memo`=`나무 API <적요>`/`토스 API`, `trade_date`=실거래일(토스는 `transactionTime` KST 날짜).
- 관심종목 대시보드(`calculate_open_position`)에도 포함된다(사용자 결정 B안). 수동 입력(미래에셋 등)과 합산되며 2023년 이전 매수분은 없어 잔여주식이 실제와 다를 수 있다.
- 되돌림: `DELETE FROM trades WHERE order_no LIKE 'namu:%' OR order_no LIKE 'toss:%'` 또는 백업 `data/trades.db.bak_20261125_201944` 복원.

## 10. 매매내역 자동 증분 동기화 (`trade_sync.py`, 2026-11-27)

§9의 1회 적재를 자동 동기화로 바꿨다. 키 규칙(`namu:`/`toss:` + hash)은 §9와 같아서, 기존 적재분과 중복되지 않는다.

- API: `POST /api/broker-trades/sync`는 마지막 성공 후 5분 안에 다시 요청하면 직전 결과에 `cached: true`를 붙여 반환한다. `GET /api/broker-trades/status`는 증권사별 건수와 마지막 거래일을 반환한다.
- 호출 시점: 종목 조회 화면 보유종목 리스트의 동기화 ④단계(보유 동기화 뒤), 그리고 일일 스냅샷 직전. 실패해도 스냅샷은 진행한다.
- 증분 범위: 증권사별로 마지막 적재 거래일 7일 전부터 오늘까지 다시 조회한다(미결제 → 결제 전환 반영). 적재 이력이 없으면 30일 전부터. 나무는 365일 단위로 나눠 조회한다. 나무 미결제 임시 건은 마지막 적재 거래일 계산에서 뺀다.
- 나무 체결일 환산 (2026-12-19): 종합거래내역의 날짜는 결제일이라 `settlement_to_trade_date()`(영업일 2일 전, `KR_MARKET_HOLIDAYS` 2023~2026)로 체결일을 저장한다. 중복 방지 키는 원본 결제일 기준을 유지해 기존 적재분과 같다.
  - 기존 데이터: 첫 나무 동기화 때 `migrate_namu_trade_dates()`가 나무 확정 건(`order_no LIKE 'namu:%'`, 미결제 임시 건 제외)의 `trade_date`를 1회 환산한다. `app_migrations` 테이블의 `namu_trade_date_settlement_to_trade_v1` 마커로 멱등. 수동 입력·토스 행은 바꾸지 않는다. 되돌림: 배포 전 DB 백업 복원(또는 `trade_to_settlement_date()`로 역환산 후 마커 삭제).
- 나무 미결제 보완 (2026-12-19): 결제일이 오늘 이후(오늘 포함)인 영업일(`namu_unsettled_days()`, 보통 2~3일)마다 주식일별주문체결조회를 호출한다. (체결일, 종목, 구분)별 체결수량에서 이미 적재된 확정 건 수량을 뺀 나머지를 `memo='나무 API (미결제)'` 임시 건 1행으로 적재한다(단가 = 체결금액 합 / 수량, 반올림). 임시 건은 매 동기화 때 지우고 다시 만들어서, 결제되어 확정 건이 들어오면 자동으로 사라진다. 체결 조회가 실패하면 확정 건 적재는 계속하고 기존 임시 건은 그대로 두며, 응답 `namu.unsettled_error`에 사유를 담는다. 성공하면 `namu.unsettled`(적재한 임시 건 수)를 담는다.
- 중복 제외: `order_no`가 같거나, 수동 입력 행과 종목·일자·구분·수량·단가가 일치하면 건너뛴다.
- 실패 격리: 증권사별로 따로 처리한다. 한쪽이 실패하면 응답의 해당 키에 `{error}`를 담는다. 둘 다 성공할 때만 쓰로틀 캐시를 갱신한다.
- 응답: `{synced_at, cached, namu: {from,to,fetched,inserted,skipped} | {error}, toss: …}` (프론트 `BrokerTradesSyncResult`).
- 관심종목 정리: 보유 동기화(`holdings_sync.sync_to_db`) 때 나무·토스 보유종목과 겹치는 `watchlist` 행을 같은 트랜잭션에서 삭제하고, 응답에 `watchlist_removed`를 담는다. 프론트는 이 값이나 신규 매매이력 건수가 0보다 크면 관심종목과 매매이력을 다시 불러온다.
- 테스트: `test_trade_sync.py` (mock, 임시 DB).
