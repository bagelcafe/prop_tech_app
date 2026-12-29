import { useState, useEffect, useCallback, useMemo, useRef } from 'react'
import type { ReactNode } from 'react'
import {
  Card, CardContent, Box, Typography, Button, Chip, Alert, Skeleton,
  Table, TableBody, TableCell, TableContainer, TableHead, TableRow,
  ToggleButton, ToggleButtonGroup, TableSortLabel,
} from '@mui/material'
import RefreshIcon from '@mui/icons-material/Refresh'
import AccountBalanceWalletIcon from '@mui/icons-material/AccountBalanceWallet'
import { fetchHoldings, fetchPrices, syncBrokerTrades, syncNamuHoldings, syncTossHoldings } from '../api'
import type { NamuSyncResult } from '../api'

export type HoldingBroker = 'namuh' | 'toss'

export interface BrokerHoldingRow {
  broker: HoldingBroker
  code: string
  name: string
  quantity: number
  avgPrice: number
}

export const HOLDING_BROKER_LABELS: Record<HoldingBroker, string> = { namuh: '나무', toss: '토스' }
export const HOLDING_BROKER_COLORS: Record<HoldingBroker, string> = { namuh: '#10b981', toss: '#3b82f6' }

interface Props {
  onStockClick?: (code: string) => void
  onRowsLoaded?: (rows: BrokerHoldingRow[]) => void
  selectedCode?: string
  // 동기화 결과: 관심종목에서 삭제된 보유종목 수, 새로 적재된 매매이력 수 (부모가 관심종목·매매이력 재조회)
  onSynced?: (info: { watchlistRemoved: number; tradesInserted: number }) => void
}

type SortKey = 'broker' | 'name' | 'quantity' | 'avgPrice' | 'buy' | 'cur' | 'evalAmount' | 'profit' | 'rate'

const COLUMNS: { key: SortKey; label: string; align: 'left' | 'right' }[] = [
  { key: 'broker', label: '증권사', align: 'left' },
  { key: 'name', label: '종목명', align: 'left' },
  { key: 'quantity', label: '수량', align: 'right' },
  { key: 'avgPrice', label: '평균단가', align: 'right' },
  { key: 'buy', label: '매입금액', align: 'right' },
  { key: 'cur', label: '현재가', align: 'right' },
  { key: 'evalAmount', label: '평가금액', align: 'right' },
  { key: 'profit', label: '평가손익', align: 'right' },
  { key: 'rate', label: '수익률', align: 'right' },
]

// 정렬 값: 현재가 기반 컬럼은 시세 미수신(undefined/null)이면 NaN → 항상 맨 아래
function sortValue(r: BrokerHoldingRow, key: SortKey, cur: number | null | undefined): string | number {
  const buy = r.avgPrice * r.quantity
  const price = typeof cur === 'number' ? cur : NaN
  switch (key) {
    case 'broker': return HOLDING_BROKER_LABELS[r.broker]
    case 'name': return r.name
    case 'quantity': return r.quantity
    case 'avgPrice': return r.avgPrice
    case 'buy': return buy
    case 'cur': return price
    case 'evalAmount': return price * r.quantity
    case 'profit': return price * r.quantity - buy
    case 'rate': return r.avgPrice > 0 ? (price - r.avgPrice) / r.avgPrice * 100 : NaN
  }
}

const PRICE_CHUNK = 5

const fmt = (v: number): string => (Number.isFinite(v) && v !== 0 ? new Intl.NumberFormat('ko-KR').format(Math.round(v)) : '-')
const fmtRate = (v: number): string => (Number.isFinite(v) ? `${v > 0 ? '+' : ''}${v.toFixed(2)}%` : '-')
const rateColor = (v: number): string => (!Number.isFinite(v) || v === 0 ? 'text.secondary' : v > 0 ? '#e11d48' : '#2563eb')

export default function BrokerHoldingsList({ onStockClick, onRowsLoaded, selectedCode, onSynced }: Props) {
  const [rows, setRows] = useState<BrokerHoldingRow[]>([])
  const [dbLoaded, setDbLoaded] = useState(false)
  // undefined = 조회 중, null = 조회 실패
  const [prices, setPrices] = useState<Record<string, number | null>>({})
  const [syncing, setSyncing] = useState(false)
  const [syncInfo, setSyncInfo] = useState<Partial<Record<HoldingBroker, NamuSyncResult>>>({})
  const [errors, setErrors] = useState<string[]>([])
  const [filter, setFilter] = useState<HoldingBroker | 'all'>('all')
  const [sortKey, setSortKey] = useState<SortKey | null>(null)  // null = 매입금액 내림차순(기본)
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc')
  const [tradeLabel, setTradeLabel] = useState('')
  const generation = useRef(0)
  const requested = useRef<Set<string>>(new Set())

  // ① DB 보유종목 (외부 호출 없음)
  const readDb = useCallback(async (): Promise<BrokerHoldingRow[]> => {
    const { items } = await fetchHoldings()
    const next = items
      .filter((h) => h.broker === 'namuh' || h.broker === 'toss')
      .map((h) => ({ broker: h.broker as HoldingBroker, code: h.stock_code, name: h.stock_name,
        quantity: h.quantity, avgPrice: h.avg_buy_price }))
      .sort((a, b) => b.avgPrice * b.quantity - a.avgPrice * a.quantity)
    setRows(next)
    setDbLoaded(true)
    onRowsLoaded?.(next)
    return next
  }, [onRowsLoaded])

  // ③ 아직 요청하지 않은 종목 현재가를 5종목씩 순차 조회해 점진 표시
  const loadPrices = useCallback(async (codes: string[], gen: number) => {
    const pending = [...new Set(codes)].filter((c) => !requested.current.has(c))
    pending.forEach((c) => requested.current.add(c))
    for (let i = 0; i < pending.length; i += PRICE_CHUNK) {
      if (generation.current !== gen) return
      const chunk = pending.slice(i, i + PRICE_CHUNK)
      let result: Record<string, number | null>
      try {
        result = await fetchPrices(chunk)
      } catch {
        result = Object.fromEntries(chunk.map((c) => [c, null]))
      }
      if (generation.current !== gen) return
      setPrices((prev) => ({ ...prev, ...result }))
    }
  }, [])

  const load = useCallback(async () => {
    const gen = ++generation.current
    requested.current = new Set()
    setPrices({})
    setErrors([])
    let current: BrokerHoldingRow[] = []
    try {
      current = await readDb()
    } catch (e) {
      setErrors([`보유종목 DB 조회 실패 (${e instanceof Error ? e.message : ''})`])
    }
    void loadPrices(current.map((r) => r.code), gen)

    // ② 증권사 API로 DB 보정 → 변경 시 목록 재조회 + 새 종목 현재가 조회
    setSyncing(true)
    const [namu, toss] = await Promise.allSettled([syncNamuHoldings(), syncTossHoldings()])
    if (generation.current !== gen) return
    const nextErrors: string[] = []
    const info: Partial<Record<HoldingBroker, NamuSyncResult>> = {}
    if (namu.status === 'fulfilled') info.namuh = namu.value
    else nextErrors.push(`나무증권 동기화 실패 — DB 내역 표시 (${namu.reason instanceof Error ? namu.reason.message : ''})`)
    if (toss.status === 'fulfilled') info.toss = toss.value
    else nextErrors.push(`토스증권 동기화 실패 — DB 내역 표시 (${toss.reason instanceof Error ? toss.reason.message : ''})`)
    setSyncInfo(info)
    setErrors((prev) => [...prev, ...nextErrors])
    if (Object.values(info).some((r) => r && !r.cached)) {
      try {
        const synced = await readDb()
        void loadPrices(synced.map((r) => r.code), gen)
      } catch { /* 직전 목록 유지 */ }
    }
    const watchlistRemoved = Object.values(info).reduce((n, r) => n + (r && !r.cached ? r.watchlist_removed ?? 0 : 0), 0)

    // ④ 체결내역 → 매매이력 증분 동기화 (서버 5분 쓰로틀)
    let tradesInserted = 0
    let tradesChanged = 0 // 확정 신규 + 나무 미결제 임시 건(매 동기화 재적재) → 매매이력 재조회 판단
    try {
      const trades = await syncBrokerTrades()
      if (generation.current !== gen) return
      const tradeErrors: string[] = []
      for (const [key, label] of [['namu', '나무'], ['toss', '토스']] as const) {
        const r = trades[key]
        if (!r) continue
        if ('error' in r) tradeErrors.push(`${label} 매매이력 동기화 실패 (${r.error})`)
        else {
          if (r.unsettled_error) tradeErrors.push(`${label} 미결제 체결 조회 실패 (${r.unsettled_error})`)
          if (!trades.cached) {
            tradesInserted += r.inserted
            tradesChanged += r.inserted + (r.unsettled ?? 0)
          }
        }
      }
      setErrors((prev) => [...prev, ...tradeErrors])
      setTradeLabel(`매매이력 ${trades.synced_at.slice(11, 16)}${tradesInserted ? ` +${tradesInserted}건` : ''}`)
    } catch (e) {
      setErrors((prev) => [...prev, `매매이력 동기화 실패 (${e instanceof Error ? e.message : ''})`])
    }
    setSyncing(false)
    if (watchlistRemoved || tradesChanged) onSynced?.({ watchlistRemoved, tradesInserted: tradesChanged })
  }, [readDb, loadPrices, onSynced])

  useEffect(() => { void load() }, [load])

  const visible = useMemo(() => rows.filter((r) => filter === 'all' || r.broker === filter), [rows, filter])
  const sorted = useMemo(() => {
    if (!sortKey) return visible
    const sign = sortDir === 'asc' ? 1 : -1
    return [...visible].sort((a, b) => {
      const x = sortValue(a, sortKey, prices[a.code])
      const y = sortValue(b, sortKey, prices[b.code])
      if (typeof x === 'string' && typeof y === 'string') return sign * x.localeCompare(y, 'ko-KR')
      const nx = Number(x), ny = Number(y)
      if (!Number.isFinite(nx) && !Number.isFinite(ny)) return 0
      if (!Number.isFinite(nx)) return 1
      if (!Number.isFinite(ny)) return -1
      return sign * (nx - ny)
    })
  }, [visible, sortKey, sortDir, prices])

  const handleSort = (key: SortKey) => {
    if (sortKey === key) setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
    else { setSortKey(key); setSortDir('desc') }
  }
  const totals = useMemo(() => {
    const buy = visible.reduce((s, r) => s + r.avgPrice * r.quantity, 0)
    const priced = visible.filter((r) => typeof prices[r.code] === 'number')
    const pricedBuy = priced.reduce((s, r) => s + r.avgPrice * r.quantity, 0)
    const evaluation = priced.reduce((s, r) => s + (prices[r.code] as number) * r.quantity, 0)
    return { buy, evaluation, profit: evaluation - pricedBuy, rate: pricedBuy > 0 ? (evaluation - pricedBuy) / pricedBuy * 100 : NaN, priced: priced.length }
  }, [visible, prices])

  const syncLabel = (['namuh', 'toss'] as HoldingBroker[])
    .filter((b) => syncInfo[b])
    .map((b) => `${HOLDING_BROKER_LABELS[b]} ${syncInfo[b]!.synced_at.slice(11, 16)}`)
    .join(' · ') + (tradeLabel ? ` · ${tradeLabel}` : '')

  const priceCell = (v: number | null | undefined, node: (n: number) => ReactNode) =>
    v === undefined ? <Skeleton variant="text" width={56} sx={{ ml: 'auto' }} /> : v === null ? '-' : node(v)

  return (
    <Card sx={{ mb: 3 }}>
      <CardContent sx={{ p: 2, '&:last-child': { pb: 2 } }}>
        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1.5, flexWrap: 'wrap', gap: 1 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
            <AccountBalanceWalletIcon sx={{ color: '#10b981', fontSize: 22 }} />
            <Typography variant="h6" sx={{ fontSize: '1rem' }}>보유종목 (나무·토스 국내)</Typography>
            <Chip label={`${visible.length}종목`} size="small" sx={{ fontSize: '0.7rem', height: 20 }} />
            <Typography variant="caption" color="text.secondary">
              {syncing ? '계좌 동기화 중…' : syncLabel ? `동기화 ${syncLabel}` : ''}
            </Typography>
          </Box>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <ToggleButtonGroup size="small" value={filter} exclusive onChange={(_, v) => v && setFilter(v)}>
              <ToggleButton value="all" sx={{ py: 0.25, fontSize: '0.75rem' }}>전체</ToggleButton>
              <ToggleButton value="namuh" sx={{ py: 0.25, fontSize: '0.75rem' }}>나무</ToggleButton>
              <ToggleButton value="toss" sx={{ py: 0.25, fontSize: '0.75rem' }}>토스</ToggleButton>
            </ToggleButtonGroup>
            <Button size="small" startIcon={<RefreshIcon />} onClick={() => void load()} disabled={syncing}
              variant="outlined" sx={{ fontSize: '0.75rem' }}>
              새로고침
            </Button>
          </Box>
        </Box>

        {errors.map((msg) => <Alert key={msg} severity="warning" sx={{ mb: 1, py: 0 }}>{msg}</Alert>)}

        {!dbLoaded && errors.length === 0 && (
          <Typography variant="body2" color="text.secondary" sx={{ textAlign: 'center', py: 3 }}>보유종목 불러오는 중…</Typography>
        )}

        {dbLoaded && visible.length === 0 && (
          <Typography variant="body2" color="text.secondary" sx={{ textAlign: 'center', py: 3 }}>
            {syncing ? '계좌 동기화 중…' : '보유종목이 없습니다.'}
          </Typography>
        )}

        {visible.length > 0 && (
          <TableContainer>
            <Table size="small" sx={{ '& th, & td': { px: 1, py: 0.75, fontSize: '0.8rem', whiteSpace: 'nowrap' } }}>
              <TableHead>
                <TableRow sx={{ '& th': { fontWeight: 700, bgcolor: 'action.hover', borderBottom: '2px solid', borderColor: 'divider' } }}>
                  {COLUMNS.map((c) => (
                    <TableCell key={c.key} align={c.align} sortDirection={sortKey === c.key ? sortDir : false}>
                      <TableSortLabel
                        active={sortKey === c.key}
                        direction={sortKey === c.key ? sortDir : 'desc'}
                        onClick={() => handleSort(c.key)}
                      >
                        {c.label}
                      </TableSortLabel>
                    </TableCell>
                  ))}
                </TableRow>
              </TableHead>
              <TableBody>
                {sorted.map((r) => {
                  const cur = prices[r.code]
                  const buy = r.avgPrice * r.quantity
                  return (
                    <TableRow
                      key={`${r.broker}-${r.code}`}
                      hover
                      selected={r.code === selectedCode}
                      sx={{ cursor: 'pointer' }}
                      onClick={() => onStockClick?.(r.code)}
                    >
                      <TableCell>
                        <Chip label={HOLDING_BROKER_LABELS[r.broker]} size="small" variant="outlined"
                          sx={{ height: 20, fontSize: '0.68rem', color: HOLDING_BROKER_COLORS[r.broker], borderColor: HOLDING_BROKER_COLORS[r.broker] }} />
                      </TableCell>
                      <TableCell>
                        <Typography variant="body2" fontWeight={600} sx={{ fontSize: '0.8rem' }}>{r.name}</Typography>
                        <Typography variant="caption" color="text.secondary" sx={{ fontSize: '0.65rem' }}>{r.code}</Typography>
                      </TableCell>
                      <TableCell align="right" sx={{ fontFamily: 'monospace' }}>{fmt(r.quantity)}주</TableCell>
                      <TableCell align="right" sx={{ fontFamily: 'monospace' }}>{fmt(r.avgPrice)}</TableCell>
                      <TableCell align="right" sx={{ fontFamily: 'monospace' }}>{fmt(buy)}</TableCell>
                      <TableCell align="right" sx={{ fontFamily: 'monospace', fontWeight: 600 }}>{priceCell(cur, (p) => fmt(p))}</TableCell>
                      <TableCell align="right" sx={{ fontFamily: 'monospace', fontWeight: 600 }}>{priceCell(cur, (p) => fmt(p * r.quantity))}</TableCell>
                      <TableCell align="right" sx={{ fontFamily: 'monospace', fontWeight: 600 }}>
                        {priceCell(cur, (p) => {
                          const profit = p * r.quantity - buy
                          return <Box component="span" sx={{ color: rateColor(profit) }}>{profit > 0 ? '+' : ''}{fmt(profit)}</Box>
                        })}
                      </TableCell>
                      <TableCell align="right" sx={{ fontFamily: 'monospace', fontWeight: 600 }}>
                        {priceCell(cur, (p) => {
                          const rate = r.avgPrice > 0 ? (p - r.avgPrice) / r.avgPrice * 100 : NaN
                          return <Box component="span" sx={{ color: rateColor(rate) }}>{fmtRate(rate)}</Box>
                        })}
                      </TableCell>
                    </TableRow>
                  )
                })}
                <TableRow sx={{ '& td': { fontWeight: 700, borderTop: '2px solid', borderColor: 'divider', borderBottom: 0 } }}>
                  <TableCell colSpan={4}>
                    합계
                    {totals.priced < visible.length && (
                      <Typography component="span" variant="caption" color="text.secondary" sx={{ ml: 1 }}>
                        (시세 반영 {totals.priced}/{visible.length})
                      </Typography>
                    )}
                  </TableCell>
                  <TableCell align="right" sx={{ fontFamily: 'monospace' }}>{fmt(totals.buy)}</TableCell>
                  <TableCell />
                  <TableCell align="right" sx={{ fontFamily: 'monospace' }}>{fmt(totals.evaluation)}</TableCell>
                  <TableCell align="right" sx={{ fontFamily: 'monospace', color: rateColor(totals.profit) }}>
                    {totals.profit > 0 ? '+' : ''}{fmt(totals.profit)}
                  </TableCell>
                  <TableCell align="right" sx={{ fontFamily: 'monospace', color: rateColor(totals.rate) }}>{fmtRate(totals.rate)}</TableCell>
                </TableRow>
              </TableBody>
            </Table>
          </TableContainer>
        )}
      </CardContent>
    </Card>
  )
}
