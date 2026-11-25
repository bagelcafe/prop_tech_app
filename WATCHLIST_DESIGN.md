# 관심종목 대시보드 설계

## 개요

KiwoomPage에 **관심종목 테이블** 섹션을 추가하여, 등록된 종목들의 현재가/3개월 고저/매수매도가 정보를 한눈에 보여준다.

## UI 레이아웃

```
┌───────────────────────────────────────────────────────────────────────────────┐
│  🏠 키움 주식 정보                                       [토큰상태] [갱신]    │
├───────────────────────────────────────────────────────────────────────────────┤
│  📋 관심종목 대시보드                                              [새로고침] │
│  ┌──────┬──────┬───────┬───────┬─────┬─────┬──────┬──────────┬──────────┐    │
│  │종목명│현재가│3M고가 │3M저가 │매수가│매도가│수익률│고가대비↓ │저가대비↑ │    │
│  ├──────┼──────┼───────┼───────┼─────┼─────┼──────┼──────────┼──────────┤    │
│  │삼성..│72,000│78,500 │65,200 │68,000│  -  │+5.9% │ -8.3%   │ +10.4%   │    │
│  │SK..  │185K  │210K   │170K   │175K  │195K │+5.7% │ -11.9%  │ +8.8%    │    │
│  └──────┴──────┴───────┴───────┴─────┴─────┴──────┴──────────┴──────────┘    │
├───────────────────────────────────────────────────────────────────────────────┤
│  🔍 종목 검색  [_______________] [검색] [★]                                   │
├───────────────────────────────────────────────────────────────────────────────┤
│  📊 차트 / 종목 상세 (기존과 동일)                                            │
├───────────────────────────────────────────────────────────────────────────────┤
│  📝 매매 이력 (기존과 동일)                                                   │
└───────────────────────────────────────────────────────────────────────────────┘
```

## 테이블 컬럼 정의

| # | 컬럼명 | 필드명 | 설명 | 계산식 |
|---|--------|--------|------|--------|
| 1 | 종목명 | `stock_name` | 종목 이름 | - |
| 2 | 현재가 | `cur_prc` | 현재 주가 | ka10001 API |
| 3 | 3M 고가 | `high_3m` | 최근 3개월 최고가 | max(일봉 high_pric) |
| 4 | 3M 저가 | `low_3m` | 최근 3개월 최저가 | min(일봉 low_pric) |
| 5 | 매수가 | `avg_buy_price` | 매수 가중평균가 | trades 테이블에서 계산 |
| 6 | 매도가 | `avg_sell_price` | 매도 가중평균가 | trades 테이블에서 계산 |
| 7 | 수익률 | `profit_rate` | 매수가 대비 현재가 수익률 | `(cur_prc - avg_buy_price) / avg_buy_price * 100` |
| 8 | 고가대비↓ | `high_drop_rate` | 3개월 최고가 대비 현재가 하락률 | `(cur_prc - high_3m) / high_3m * 100` (음수) |
| 9 | 저가대비↑ | `low_rise_rate` | 3개월 최저가 대비 현재가 상승률 | `(cur_prc - low_3m) / low_3m * 100` (양수) |

## DB 스키마

SQLite `trades.db`에 테이블 추가:

```sql
CREATE TABLE IF NOT EXISTS watchlist (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_code  TEXT NOT NULL UNIQUE,
    stock_name  TEXT NOT NULL,
    added_at    TEXT NOT NULL
);
```

## Backend API

### 관심종목 CRUD

| Method | Path | 설명 |
|--------|------|------|
| `GET` | `/api/watchlist` | 관심종목 목록 조회 |
| `POST` | `/api/watchlist` | 관심종목 추가 `{stock_code, stock_name}` |
| `DELETE` | `/api/watchlist/{stock_code}` | 관심종목 삭제 |

### 관심종목 요약 조회

| Method | Path | 설명 |
|--------|------|------|
| `GET` | `/api/watchlist/summary` | 전 종목 현재가 + 3개월 고저 + 매수/매도가 + 파생 비율 일괄 조회 |

#### `/api/watchlist/summary` 처리 로직

1. `watchlist` 테이블에서 종목 코드 목록 조회
2. 각 종목에 대해:
   - `ka10001` → 현재가(`cur_prc`)
   - `ka10081` → 최근 ~65영업일(3개월) 일봉 → `max(high_pric)`, `min(low_pric)`
   - `trades` 테이블 → 매수 가중평균가, 매도 가중평균가 계산
3. 파생 비율 계산:
   - `profit_rate` = (cur_prc - avg_buy_price) / avg_buy_price * 100 (매수가 있을 때)
   - `high_drop_rate` = (cur_prc - high_3m) / high_3m * 100 (항상 ≤ 0)
   - `low_rise_rate` = (cur_prc - low_3m) / low_3m * 100 (항상 ≥ 0)
4. 결과 반환

#### 응답 형식

```json
{
  "items": [
    {
      "stock_code": "005930",
      "stock_name": "삼성전자",
      "cur_prc": 72000,
      "change_rate": "+1.25",
      "high_3m": 78500,
      "low_3m": 65200,
      "avg_buy_price": 68000,
      "avg_sell_price": null,
      "buy_qty": 100,
      "sell_qty": 0,
      "profit_rate": 5.88,
      "high_drop_rate": -8.28,
      "low_rise_rate": 10.43
    }
  ]
}
```

#### 매수/매도 평균가 계산

```sql
SELECT trade_type,
       SUM(quantity) as total_qty,
       SUM(amount) as total_amount
FROM trades
WHERE stock_code = ?
GROUP BY trade_type
-- avg_buy_price = total_amount / total_qty (trade_type='매수')
-- avg_sell_price = total_amount / total_qty (trade_type='매도')
```

#### 비율 계산 공식

```python
# 수익률: 매수가 대비 현재가
profit_rate = (cur_prc - avg_buy_price) / avg_buy_price * 100  # null if no buy

# 최고가 대비 하락률: 3개월 최고가에서 얼마나 하락했는지
high_drop_rate = (cur_prc - high_3m) / high_3m * 100  # 항상 ≤ 0 (최고가가 현재가일 때 0)

# 최저가 대비 상승률: 3개월 최저가에서 얼마나 상승했는지
low_rise_rate = (cur_prc - low_3m) / low_3m * 100  # 항상 ≥ 0 (최저가가 현재가일 때 0)
```

## Frontend

### 타입 (`types/index.ts`)

```typescript
export interface WatchlistItem {
  stock_code: string
  stock_name: string
  cur_prc: number
  change_rate: string
  high_3m: number
  low_3m: number
  avg_buy_price: number | null
  avg_sell_price: number | null
  buy_qty: number
  sell_qty: number
  profit_rate: number | null
  high_drop_rate: number | null
  low_rise_rate: number | null
}
```

### API 함수 (`api/index.ts`)

```typescript
export const fetchWatchlist = () => api.get('/kiwoom/api/watchlist')
export const addToWatchlist = (stock_code: string, stock_name: string) =>
  api.post('/kiwoom/api/watchlist', { stock_code, stock_name })
export const removeFromWatchlist = (stock_code: string) =>
  api.delete(`/kiwoom/api/watchlist/${stock_code}`)
export const fetchWatchlistSummary = () =>
  api.get('/kiwoom/api/watchlist/summary')
```

### 컴포넌트 (`components/WatchlistTable.tsx`)

- MUI `Table` 기반 관심종목 리스트
- 컬럼: 종목명, 현재가, 등락률, 3개월 고가, 3개월 저가, 매수가, 매도가, 수익률, 고가대비↓, 저가대비↑, 삭제
- 종목명 클릭 시 해당 종목 상세 조회 트리거
- 상승/하락 색상 (빨강/파랑)
- 비율 셀에 조건부 색상 (하락=파랑, 상승=빨강)
- 새로고침 버튼

### KiwoomPage 변경

- 관심종목 테이블을 검색 카드 상단에 배치
- 종목 조회 시 "★ 관심종목 추가" 버튼 표시
- 매매 이력 등록 시 자동으로 관심종목에 추가

## UX 흐름

```
KiwoomPage 진입
  → watchlist/summary API 호출
  → 관심종목 테이블 렌더링

종목 검색/조회
  → 관심종목에 없으면 "★ 추가" 버튼
  → 있으면 "☆ 해제" 버튼

매매 이력 등록
  → 자동으로 관심종목에 추가

테이블 행 클릭
  → 해당 종목 상세 차트 표시
```

## API 호출 최적화

| 고려사항 | 해결 방안 |
|---------|----------|
| API Rate Limit | 종목 간 0.3초 딜레이로 순차 호출 |
| 3개월 일봉 | `ka10081` 1회 호출로 120일 데이터 수신 |
| 페이지 진입 시 지연 | 로딩 스피너 표시 |
| 캐시 | summary 결과를 5분간 메모리 캐시 |

## 증권사 보유종목 리스트 (나무·토스 국내)

키움주식 → 종목 조회 페이지에서 관심종목 대시보드 **아래**에 나무증권·토스증권 국내 보유종목 리스트를 표시한다. 행을 선택하면 관심종목 클릭과 같은 흐름(`handleWatchlistStockClick`)으로 종목 정보 → 일봉 차트 → 매매 이력을 보여준다.

```
관심종목 대시보드
보유종목 (나무·토스 국내)   [전체|나무|토스] [새로고침]
  증권사 | 종목명 | 수량 | 평균단가 | 현재가 | 평가금액 | 평가손익 | 수익률   (+ 합계 행)
종목 검색
종목 정보 카드
일봉 차트 — 매매이력 B/S 마커 + 보유 평균단가 점선(증권사별 색상)
매매 이력
```

- 컴포넌트: `components/BrokerHoldingsList.tsx`
- 데이터
  - 나무: `syncNamuHoldings()`(서버 60초 쓰로틀) 후 `fetchAssetSummary()`의 `brokers.namuh.holdings` — 평가금액은 키움 현재가 기준 ([NAMU_OPENAPI_DESIGN.md](./NAMU_OPENAPI_DESIGN.md)). 동기화 실패 시 경고 표시 후 마지막 동기화 DB 내역 사용.
  - 토스: `fetchTossHoldings()`의 `currency === 'KRW'` 종목(실계좌, 토스 평가금액). 수동 등록된 토스 DB 내역은 사용하지 않는다.
  - 두 조회는 병렬(`Promise.allSettled`)로, 한쪽 실패 시 다른 쪽은 그대로 표시한다. 기본 정렬은 평가금액 내림차순.
- 선택 행은 현재 조회 종목(`info.stk_cd`)과 같으면 하이라이트한다.
- 차트 평균단가선 (`KiwoomChart` `avgLines` prop)
  - 현재 조회 종목이 보유종목이면 증권사별 평균단가를 `ReferenceLine` 점선으로 표시(나무 초록, 토스 파랑). 검색·관심종목에서 조회해도 동일 적용.
  - 평균단가가 차트 가격 범위 밖이면 선은 숨기고(`ifOverflow="hidden"`, 캔들 축 왜곡 방지) 헤더 범례에 "(차트 범위 밖)"으로 표기한다.
- 매수/매도 마커는 기존 `trades` 테이블(수동 매매이력) 기준이다. 증권사 실제 체결내역 연동은 추후 과제.

### 개선 설계 (2026-11-25, 구현됨): DB 우선 표시 + 현재가 지연 로딩

현재 구현은 나무 동기화 → 자산 요약(전 종목 현재가 순차 조회, 종목당 0.3초) 완료 후에야 리스트가 보여 첫 진입이 수 초 걸린다. 이를 **DB 목록 즉시 표시 → 현재가는 나중에 채움** 구조로 바꾼다.

#### 단계별 흐름

```
① DB 읽기 (즉시, 외부 호출 없음)
   GET /kiwoom/api/holdings  → broker in (namuh, toss) 행으로 리스트 렌더
   - 표시: 증권사·종목명·수량·평균단가·매입금액 / 현재가·평가금액·손익·수익률은 "…"(스켈레톤)
   - 상단에 마지막 동기화 시각 (GET /api/namu/status, GET /api/toss/status)

② 증권사 동기화 (백그라운드, 병렬)
   POST /api/namu/sync , POST /api/toss/sync   (각 60초 쓰로틀)
   - 응답의 added+removed+updated 중 변경이 있으면 ①을 다시 읽어 목록 갱신
   - 실패 시 경고만 표시, DB 목록 유지

③ 현재가 채우기 (②와 독립, ① 직후 시작)
   POST /kiwoom/api/prices {codes:[...]}  을 5종목씩 순차 요청
   - 응답이 올 때마다 해당 행의 현재가·평가금액·손익·수익률·합계 갱신 (점진 표시)
   - ②로 새 종목이 생기면 그 코드만 추가 요청
```

- 첫 화면 표시는 SQLite 조회만으로 끝나 즉시 나타나고, 현재가는 5종목 단위로 순서대로 채워진다(5종목 ≈ 1.5초, 캐시 히트 시 즉시).
- 평가금액·손익은 **나무·토스 모두 키움 현재가 기준**으로 계산해 자산 조회 화면과 일치시킨다(토스 API 평가금액 미사용).

#### 백엔드 변경

| 항목 | 내용 |
|------|------|
| `POST /kiwoom/api/prices` (신규) | 본문 `{codes: string[]}`(1~10개, `^[A-Z0-9]{6}$` 검증, 중복 제거). 기존 `_fetch_current_price`(5분 캐시, 종목 간 0.3초) 재사용. 응답 `{prices: {code: cur_prc}}`, 조회 실패 종목은 `null`. |
| `toss_service.save_domestic_holdings()` + `POST /api/toss/sync`, `GET /api/toss/status` (신규) | **`GET /api/toss/holdings`(자산 조회 등) 성공 시마다** 자동 저장되며, `/sync`는 60초 쓰로틀로 같은 저장을 수행. 토스 실계좌의 **KRW 종목만** `holdings`(broker=`toss`)에 mirror 동기화(갱신·추가·삭제). 수량 정수 검증(`holdings.quantity` INTEGER), 평균단가 `averagePurchasePrice`. 나무와 동일하게 전체 검증 후 한 트랜잭션 반영, 60초 쓰로틀, 결과는 `broker_sync_state`(broker=`toss`)에 기록. USD 종목은 저장하지 않음(해외종목 화면은 기존 실시간 조회 유지). |
| 공통화 | `holdings_sync.py`(신규): `merge_positions`(종목 합산·가중평균), `apply_holdings`/`sync_to_db`(mirror 반영 + `broker_sync_state` 기록), `record_error`, `get_sync_state`. 나무·토스가 공유. |
| 토스 저장 안전장치 | 계좌 0건이면 저장 중단(전량 삭제 방지), 수량 비정수·코드 형식 오류 시 DB 미변경. 저장 실패는 `/holdings` 응답에 영향 없이 경고 로그 + `broker_sync_state.last_error`. 평균단가 = Σ`purchaseAmount` / Σ수량(복수 계좌 합산). |

토스 DB 동기화의 영향:
- 기존 수동 등록 토스 행(현재 1건)은 첫 동기화에서 API 값으로 교체·삭제된다 → 실행 전 `trades.db` 백업.
- 자산 조회 화면은 이미 토스 요약을 실계좌 값으로 덮어쓰므로 표시 변화 없음. 일별 스냅샷·히스토리 재구성도 토스 실계좌 우선 로직이 있어 영향 없음.

#### 프론트 변경

- `BrokerHoldingsList`: `fetchAssetSummary`/`fetchTossHoldings` 의존 제거 → `fetchHoldings()` + `fetchPrices(codes)` + `syncNamuHoldings()`/`syncTossHoldings()`.
- 행 상태: `price: number | null | undefined` (`undefined`=로딩 중 스켈레톤, `null`=조회 실패 "-").
- 합계 행: 매입금액은 즉시, 평가금액·손익은 현재가가 모두 채워진 종목 기준으로 표시하고 "(n/m 종목 시세 반영)"을 함께 표기.
- 평균단가선(`avgLines`)은 ① DB 값으로 바로 계산되므로 차트에 지연 없이 표시된다.
- 새로고침 버튼: ②(쓰로틀 무시하지 않음) + ③ 재실행.
