import { useState, useEffect, useCallback, useMemo, useRef } from 'react'
import type { ReactNode } from 'react'
import {
  Card, CardContent, Box, Typography, Button, Chip, Alert, Skeleton,
  Table, TableBody, TableCell, TableContainer, TableHead, TableRow,
  ToggleButton, ToggleButtonGroup,
} from '@mui/material'
import RefreshIcon from '@mui/icons-material/Refresh'
import AccountBalanceWalletIcon from '@mui/icons-material/AccountBalanceWallet'
import { fetchHoldings, fetchPrices, syncNamuHoldings, syncTossHoldings } from '../api'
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
}

const PRICE_CHUNK = 5

const fmt = (v: number): string => (Number.isFinite(v) && v !== 0 ? new Intl.NumberFormat('ko-KR').format(Math.round(v)) : '-')
const fmtRate = (v: number): string => (Number.isFinite(v) ? `${v > 0 ? '+' : ''}${v.toFixed(2)}%` : '-')
const rateColor = (v: number): string => (!Number.isFinite(v) || v === 0 ? 'text.secondary' : v > 0 ? '#e11d48' : '#2563eb')

export default function BrokerHoldingsList({ onStockClick, onRowsLoaded, selectedCode }: Props) {
  const [rows, setRows] = useState<BrokerHoldingRow[]>([])
  const [dbLoaded, setDbLoaded] = useState(false)
  // undefined = 조회 중, null = 조회 실패
  const [prices, setPrices] = useState<Record<string, number | null>>({})
  const [syncing, setSyncing] = useState(false)
  const [syncInfo, setSyncInfo] = useState<Partial<Record<HoldingBroker, NamuSyncResult>>>({})
  const [errors, setErrors] = useState<string[]>([])
  const [filter, setFilter] = useState<HoldingBroker | 'all'>('all')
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
    setSyncing(false)
  }, [readDb, loadPrices])

  useEffect(() => { void load() }, [load])

  const visible = useMemo(() => rows.filter((r) => filter === 'all' || r.broker === filter), [rows, filter])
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
    .join(' · ')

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
                  <TableCell>증권사</TableCell>
                  <TableCell>종목명</TableCell>
                  <TableCell align="right">수량</TableCell>
                  <TableCell align="right">평균단가</TableCell>
                  <TableCell align="right">매입금액</TableCell>
                  <TableCell align="right">현재가</TableCell>
                  <TableCell align="right">평가금액</TableCell>
                  <TableCell align="right">평가손익</TableCell>
                  <TableCell align="right">수익률</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {visible.map((r) => {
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
