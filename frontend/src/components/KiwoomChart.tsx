import { useMemo, useState, useCallback, useRef } from 'react'
import {
  Alert, Box, Card, CardContent, CircularProgress,
  ToggleButton, ToggleButtonGroup, Typography, useTheme,
} from '@mui/material'
import {
  ComposedChart, Line, XAxis, YAxis, CartesianGrid,
  Tooltip, ResponsiveContainer, Customized, ReferenceLine,
  BarChart, Bar, Cell,
} from 'recharts'
import type { ChartCandle, Trade } from '../types'
import type { CandleInterval, TossCandle } from '../api'

export interface AvgPriceLine { label: string; price: number; color: string }

export const CHART_INTERVALS: { value: CandleInterval; label: string }[] = [
  { value: '1d', label: '일봉' },
  { value: '1w', label: '주봉' },
  { value: '1M', label: '월봉' },
  { value: '30m', label: '30분봉' },
]

const INTERVAL_TITLES: Record<CandleInterval, string> = {
  '1d': '일봉 차트',
  '1w': '주봉 차트',
  '1M': '월봉 차트',
  '30m': '30분봉 차트',
}

interface Props {
  /** 키움 일봉 원본 (최신→과거 순) */
  data?: ChartCandle[]
  /** 토스 캔들 원본 (과거→최근 순) */
  candles?: TossCandle[]
  currency?: string
  stockName?: string
  isUp?: boolean
  trades?: Trade[]
  avgLines?: AvgPriceLine[]
  interval?: CandleInterval
  onIntervalChange?: (next: CandleInterval) => void
  loading?: boolean
  error?: string
  /** 상위 Paper/Card 안에 임베드할 때 외곽 Card를 생략 */
  embedded?: boolean
}

const formatKiwoomDate = (dt: string) => {
  if (!dt || dt.length < 8) return dt
  return `${dt.substring(4, 6)}/${dt.substring(6, 8)}`
}

const kiwoomDayKey = (dt: string) => {
  if (!dt || dt.length < 8) return dt
  return `${dt.substring(0, 4)}-${dt.substring(4, 6)}-${dt.substring(6, 8)}`
}

function calcMA(prices: number[], period: number, decimals: number): (number | null)[] {
  const factor = 10 ** decimals
  return prices.map((_, i) => {
    if (i < period - 1) return null
    const slice = prices.slice(i - period + 1, i + 1)
    const avg = slice.reduce((s, v) => s + v, 0) / period
    return Math.round(avg * factor) / factor
  })
}

const MA_DEFS = [
  { key: 'ma5',   label: 'MA5',   color: '#ef4444' },
  { key: 'ma20',  label: 'MA20',  color: '#22c55e' },
  { key: 'ma120', label: 'MA120', color: '#a855f7' },
]

interface RawNormalizedCandle {
  key: string
  tickLabel: string
  label: string
  dayKey: string
  open: number
  high: number
  low: number
  close: number
  volume: number
}

interface CandleRow extends RawNormalizedCandle {
  ma5: number | null
  ma20: number | null
  ma120: number | null
}

function normalizeKiwoomCandles(data: ChartCandle[]): RawNormalizedCandle[] {
  // 키움 응답은 최신→과거 순이므로 오래된 순으로 뒤집는다.
  return [...data].reverse().map((c) => {
    const label = formatKiwoomDate(c.dt)
    return {
      key: c.dt,
      tickLabel: label,
      label,
      dayKey: kiwoomDayKey(c.dt),
      open: Math.abs(parseInt(c.open_pric, 10)),
      high: Math.abs(parseInt(c.high_pric, 10)),
      low: Math.abs(parseInt(c.low_pric, 10)),
      close: Math.abs(parseInt(c.cur_prc, 10)),
      volume: Math.abs(parseInt(c.trde_qty, 10)),
    }
  }).filter((c) => Number.isFinite(c.open) && Number.isFinite(c.high) && Number.isFinite(c.low) && Number.isFinite(c.close) && c.high > 0)
}

function formatTossTick(date: string, interval: CandleInterval, showYear: boolean): { tick: string; label: string; dayKey: string } {
  if (interval === '30m') {
    // "YYYY-MM-DD HH:MM"
    const mmdd = date.length >= 16 ? `${date.slice(5, 7)}/${date.slice(8, 10)} ${date.slice(11, 16)}` : date
    return { tick: mmdd, label: mmdd, dayKey: date.slice(0, 10) }
  }
  if (interval === '1M') {
    // "YYYY-MM"
    const yymm = date.length >= 7 ? `${date.slice(2, 4)}/${date.slice(5, 7)}` : date
    return { tick: yymm, label: date, dayKey: date.slice(0, 7) }
  }
  // '1d' or '1w': "YYYY-MM-DD"
  const short = date.length >= 10
    ? (showYear ? `${date.slice(2, 4)}/${date.slice(5, 7)}/${date.slice(8, 10)}` : `${date.slice(5, 7)}/${date.slice(8, 10)}`)
    : date
  return { tick: short, label: date, dayKey: date.slice(0, 10) }
}

function normalizeTossCandles(candles: TossCandle[], interval: CandleInterval): RawNormalizedCandle[] {
  const years = new Set(candles.map((c) => c.date.slice(0, 4)).filter(Boolean))
  const showYear = interval === '1w' || years.size > 1
  return candles.map((c) => {
    const { tick, label, dayKey } = formatTossTick(c.date, interval, showYear)
    return {
      key: c.date,
      tickLabel: tick,
      label,
      dayKey,
      open: Number(c.open),
      high: Number(c.high),
      low: Number(c.low),
      close: Number(c.close),
      volume: Number(c.volume) || 0,
    }
  }).filter((c) => Number.isFinite(c.open) && Number.isFinite(c.high) && Number.isFinite(c.low) && Number.isFinite(c.close) && c.high > 0)
}

function fmtCurrencyValue(v: number, currency: string): string {
  if (currency === 'USD') {
    return new Intl.NumberFormat('en-US', {
      minimumFractionDigits: v < 1 ? 4 : 2,
      maximumFractionDigits: v < 1 ? 4 : 2,
    }).format(v)
  }
  return new Intl.NumberFormat('ko-KR').format(Math.round(v))
}

function formatPriceWithSymbol(v: number, currency: string): string {
  return currency === 'USD' ? `$${fmtCurrencyValue(v, currency)}` : `₩${fmtCurrencyValue(v, currency)}`
}

function formatPriceAnnotation(v: number, currency: string): string {
  return currency === 'USD' ? `$${fmtCurrencyValue(v, currency)}` : `${fmtCurrencyValue(v, currency)}원`
}

function countLabel(len: number, interval: CandleInterval): string {
  if (interval === '1w') return `최근 ${len}주`
  if (interval === '1M') return `최근 ${len}개월`
  if (interval === '30m') return `최근 ${len}봉`
  return `최근 ${len}일`
}

function mondayIso(ymd: string): string {
  const [y, m, d] = ymd.split('-').map(Number)
  const dt = new Date(Date.UTC(y, m - 1, d))
  const diff = (dt.getUTCDay() + 6) % 7
  dt.setUTCDate(dt.getUTCDate() - diff)
  return dt.toISOString().slice(0, 10)
}

// ── recharts 내부 좌표를 캡처하는 타입 ────────────────────────────────
interface AxisScale {
  scale: ((v: string | number) => number) & { bandwidth?: () => number }
}

interface ChartCoords {
  xAxisMap: Record<string, AxisScale>
  yAxisMap: Record<string, AxisScale>
  offset: { left: number; top: number; width: number; height: number }
}

// ── 캔들스틱 커스텀 레이어 ──────────────────────────────────────────────
function CandlestickLayer({ xAxisMap, yAxisMap, data, upColor, downColor }: {
  xAxisMap?: Record<string, AxisScale>
  yAxisMap?: Record<string, AxisScale>
  data: CandleRow[]
  upColor: string
  downColor: string
}) {
  const xAxis = xAxisMap && Object.values(xAxisMap)[0]
  const yAxis = yAxisMap && Object.values(yAxisMap)[0]
  if (!xAxis?.scale || !yAxis?.scale || !data?.length) return null

  const bandwidth = xAxis.scale.bandwidth ? xAxis.scale.bandwidth() : 8

  return (
    <g>
      {data.map((item, i) => {
        const cx = (xAxis.scale as (v: string) => number)(item.key)
        if (cx === undefined || isNaN(cx)) return null

        const centerX   = cx + bandwidth / 2
        const bodyWidth = Math.min(Math.max(bandwidth * 0.65, 3), 24)
        const yOpen     = (yAxis.scale as (v: number) => number)(item.open)
        const yClose    = (yAxis.scale as (v: number) => number)(item.close)
        const yHigh     = (yAxis.scale as (v: number) => number)(item.high)
        const yLow      = (yAxis.scale as (v: number) => number)(item.low)
        const candleUp  = item.close >= item.open
        const color     = candleUp ? upColor : downColor
        const bodyTop   = Math.min(yOpen, yClose)
        const bodyH     = Math.max(Math.abs(yOpen - yClose), 1)

        return (
          <g key={i}>
            <line x1={centerX} y1={yHigh} x2={centerX} y2={bodyTop} stroke={color} strokeWidth={1.2} />
            <rect x={centerX - bodyWidth / 2} y={bodyTop} width={bodyWidth} height={bodyH}
              fill={color} stroke={color} strokeWidth={0.5} />
            <line x1={centerX} y1={bodyTop + bodyH} x2={centerX} y2={yLow} stroke={color} strokeWidth={1.2} />
          </g>
        )
      })}
    </g>
  )
}

// ── 커스텀 툴팁 ─────────────────────────────────────────────────────────
function OHLCTooltip({ active, payload, currency, upColor, downColor }: {
  active?: boolean
  payload?: Array<{ payload: CandleRow }>
  currency: string
  upColor: string
  downColor: string
}) {
  const theme = useTheme()
  if (!active || !payload?.length) return null
  const d = payload[0]?.payload
  if (!d) return null

  const isDark = theme.palette.mode === 'dark'

  return (
    <Box sx={{
      bgcolor: isDark ? '#0f172a' : '#ffffff',
      border: `1px solid ${isDark ? 'rgba(148, 163, 184, 0.25)' : '#e2e8f0'}`,
      borderRadius: 1.5,
      p: 1.5,
      boxShadow: '0 4px 16px rgba(0,0,0,0.18)',
      minWidth: 165,
    }}>
      <Typography variant="caption" sx={{ fontWeight: 700, display: 'block', mb: 0.75, color: 'text.primary' }}>
        {d.label}
      </Typography>
      {[
        { label: '시가', value: d.open,  color: theme.palette.text.primary },
        { label: '고가', value: d.high,  color: upColor },
        { label: '저가', value: d.low,   color: downColor },
        { label: '종가', value: d.close, color: d.close >= d.open ? upColor : downColor, bold: true },
      ].map(({ label: l, value, color, bold }) => (
        <Box key={l} sx={{ display: 'flex', justifyContent: 'space-between', gap: 2, mb: 0.25, fontSize: '0.75rem' }}>
          <span style={{ color: theme.palette.text.secondary }}>{l}</span>
          <span style={{ color, fontWeight: bold ? 700 : 500 }}>{formatPriceWithSymbol(value, currency)}</span>
        </Box>
      ))}
      {(d.ma5 != null || d.ma20 != null || d.ma120 != null) && (
        <Box sx={{ mt: 0.75, pt: 0.75, borderTop: `1px solid ${isDark ? 'rgba(148, 163, 184, 0.15)' : '#f1f5f9'}` }}>
          {MA_DEFS.map(({ key, label: l, color }) => {
            const v = d[key as keyof CandleRow] as number | null
            return v != null ? (
              <Box key={key} sx={{ display: 'flex', justifyContent: 'space-between', gap: 2, mb: 0.2, fontSize: '0.75rem' }}>
                <span style={{ color }}>{l}</span>
                <span style={{ color, fontWeight: 500 }}>{formatPriceWithSymbol(v, currency)}</span>
              </Box>
            ) : null
          })}
        </Box>
      )}
    </Box>
  )
}

// ── 메인 컴포넌트 ────────────────────────────────────────────────────────
export default function KiwoomChart({
  data,
  candles,
  currency = 'KRW',
  stockName,
  trades = [],
  avgLines = [],
  interval = '1d',
  onIntervalChange,
  loading = false,
  error = '',
  embedded = false,
}: Props) {
  const theme = useTheme()
  const isDark = theme.palette.mode === 'dark'
  const upColor = isDark ? '#ef4444' : '#e11d48'
  const downColor = isDark ? '#3b82f6' : '#2563eb'
  const tickTextColor = isDark ? '#94a3b8' : '#64748b'

  const [coords, setCoords] = useState<ChartCoords | null>(null)
  const coordsRef = useRef<ChartCoords | null>(null)
  const captureSigRef = useRef('')

  const { chartData, minP, maxP, highInfo, lowInfo } = useMemo(() => {
    const allRaw = candles
      ? normalizeTossCandles(candles, interval)
      : data?.length
        ? normalizeKiwoomCandles(data)
        : []

    if (!allRaw.length) return { chartData: [] as CandleRow[], minP: 0, maxP: 0, highInfo: null, lowInfo: null }

    const decimals = currency === 'USD' ? 2 : 0
    const allCloses = allRaw.map((c) => c.close)
    const allMa5   = calcMA(allCloses, 5, decimals)
    const allMa20  = calcMA(allCloses, 20, decimals)
    const allMa120 = calcMA(allCloses, 120, decimals)

    // 표시할 최근 120개만 슬라이스
    const displayStart = Math.max(0, allRaw.length - 120)
    const raw   = allRaw.slice(displayStart)
    const ma5   = allMa5.slice(displayStart)
    const ma20  = allMa20.slice(displayStart)
    const ma120 = allMa120.slice(displayStart)

    const chartData: CandleRow[] = raw.map((c, i) => ({
      ...c,
      ma5: ma5[i],
      ma20: ma20[i],
      ma120: ma120[i],
    }))

    const allMA = [
      ...(ma5.filter((v): v is number => v != null)),
      ...(ma20.filter((v): v is number => v != null)),
      ...(ma120.filter((v): v is number => v != null)),
    ]

    const highs = chartData.map((c) => c.high)
    const lows  = chartData.map((c) => c.low)

    // 표시 구간 최고가 / 최저가
    let highIdx = 0, lowIdx = 0
    highs.forEach((h, i) => { if (h > highs[highIdx]) highIdx = i })
    lows.forEach((l, i)  => { if (l < lows[lowIdx])  lowIdx  = i })

    const currentPrice = chartData[chartData.length - 1].close
    const highPrice = highs[highIdx]
    const lowPrice  = lows[lowIdx]

    const highInfo = {
      key: chartData[highIdx].key,
      date: chartData[highIdx].tickLabel,
      price: highPrice,
      pctFromHigh: ((currentPrice - highPrice) / highPrice * 100).toFixed(1),
      idx: highIdx,
    }
    const lowInfo = {
      key: chartData[lowIdx].key,
      date: chartData[lowIdx].tickLabel,
      price: lowPrice,
      pctFromLow: ((currentPrice - lowPrice) / lowPrice * 100).toFixed(1),
      idx: lowIdx,
    }

    const rawMin = Math.min(...lows, ...allMA)
    const rawMax = Math.max(...highs, ...allMA)
    const minP = rawMin === rawMax ? rawMin * 0.99 : rawMin * 0.993
    const maxP = rawMin === rawMax ? rawMax * 1.01 : rawMax * 1.007

    return { chartData, minP, maxP, highInfo, lowInfo }
  }, [data, candles, interval, currency])

  const dataSig = chartData.length
    ? `${chartData.length}:${chartData[0].key}:${chartData[chartData.length - 1].key}:${minP}:${maxP}`
    : 'empty'

  const handleCapture = useCallback((c: ChartCoords) => {
    coordsRef.current = c
    const sig = `${c.offset.left}:${c.offset.top}:${c.offset.width}:${c.offset.height}:${Object.keys(c.xAxisMap).length}:${Object.keys(c.yAxisMap).length}:${dataSig}`
    if (captureSigRef.current !== sig) {
      captureSigRef.current = sig
      queueMicrotask(() => setCoords(c))
    }
  }, [dataSig])

  // trades → 캔들 키로 스냅 (30분봉은 일 단위 매매이력 시각 불일치로 미표시)
  const tradeMarkers = useMemo(() => {
    if (!trades.length || !chartData.length || interval === '30m') return []

    const firstDay = chartData[0].dayKey
    const lastDay  = chartData[chartData.length - 1].dayKey

    return trades.map((t) => {
      const ymd = t.trade_date.length === 8
        ? `${t.trade_date.slice(0, 4)}-${t.trade_date.slice(4, 6)}-${t.trade_date.slice(6, 8)}`
        : t.trade_date

      const targetBucket = interval === '1M'
        ? ymd.slice(0, 7)
        : interval === '1w'
          ? mondayIso(ymd)
          : ymd

      if (targetBucket < firstDay || targetBucket > lastDay) return null

      let candle = chartData.find((c) => c.dayKey === targetBucket)
      if (!candle) {
        const toNum = (d: string) => parseInt(d.replace(/-/g, ''), 10)
        const targetNum = toNum(targetBucket)
        let closest = chartData[0]
        let minDiff = Math.abs(toNum(chartData[0].dayKey) - targetNum)
        for (const c of chartData) {
          const diff = Math.abs(toNum(c.dayKey) - targetNum)
          if (diff < minDiff) { minDiff = diff; closest = c }
        }
        candle = closest
      }

      const displayDate = ymd.length >= 10 ? `${ymd.slice(5, 7)}/${ymd.slice(8, 10)}` : ymd
      return {
        snapKey: candle.key,
        displayDate,
        type: t.trade_type as '매수' | '매도',
        price: t.price,
        quantity: t.quantity,
        weather: t.trade_type === '매수' ? (t.memo ?? '').trim() : '',
        candle,
      }
    }).filter((m): m is NonNullable<typeof m> => m != null)
  }, [trades, chartData, interval])

  const tickByKey = useMemo(() => {
    const map = new Map<string, string>()
    chartData.forEach((c) => map.set(c.key, c.tickLabel))
    return map
  }, [chartData])

  if (!chartData.length && !onIntervalChange && !loading && !error) return null

  const tickFmt = (v: number) => {
    if (currency === 'USD') {
      return `$${v >= 1000
        ? v.toLocaleString('en-US', { maximumFractionDigits: 0 })
        : v.toLocaleString('en-US', { maximumFractionDigits: 2 })}`
    }
    return v >= 100000 ? `${(v / 10000).toFixed(0)}만` :
      v >= 10000  ? `${(v / 10000).toFixed(1)}만` :
      v >= 1000   ? `${(v / 1000).toFixed(0)}k` : String(Math.round(v))
  }

  const xTickInterval = Math.floor(chartData.length / 6)

  // ── 오버레이 SVG에서 B/S 마커 렌더링 ───────────────────────────────
  const renderMarkers = () => {
    const c = coordsRef.current || coords
    if (!c || !tradeMarkers.length) return null

    const xAxis = Object.values(c.xAxisMap)[0]
    const yAxis = Object.values(c.yAxisMap)[0]
    if (!xAxis?.scale || !yAxis?.scale) return null

    const bandwidth = xAxis.scale.bandwidth ? xAxis.scale.bandwidth() : 8
    const R = 11
    const GAP = 5

    // 같은 snapKey별로 그룹
    const grouped = new Map<string, typeof tradeMarkers>()
    tradeMarkers.forEach((m) => {
      if (!grouped.has(m.snapKey)) grouped.set(m.snapKey, [])
      grouped.get(m.snapKey)!.push(m)
    })

    const elements: React.JSX.Element[] = []

    grouped.forEach((markers, snapKey) => {
      const cx = (xAxis.scale as (v: string) => number)(snapKey)
      if (cx === undefined || isNaN(cx)) return
      const centerX = cx + bandwidth / 2

      const candle = markers[0].candle
      const yLow  = (yAxis.scale as (v: number) => number)(candle.low)
      const yHigh = (yAxis.scale as (v: number) => number)(candle.high)

      const buys  = markers.filter((m) => m.type === '매수')
      const sells = markers.filter((m) => m.type === '매도')

      if (buys.length) {
        const qty = buys.reduce((s, m) => s + m.quantity, 0)
        const weatherText = Array.from(new Set(
          buys.map((m) => (m.weather ?? '').trim()).filter(Boolean),
        )).join(', ')
        const dateLabel = buys[0].displayDate
        const buyLabel = weatherText ? `${dateLabel} ${weatherText}` : dateLabel
        const cy = yLow + GAP + R
        elements.push(
          <g key={`B-${snapKey}`}>
            <circle cx={centerX} cy={cy} r={R} fill={upColor} opacity={0.92} />
            <text x={centerX} y={cy + 5} textAnchor="middle"
              fontSize={12} fontWeight="bold" fill="#fff" fontFamily="Arial, sans-serif">B</text>
            {qty > 1 && (
              <text x={centerX} y={cy + R + 11} textAnchor="middle"
                fontSize={9} fill={upColor} fontWeight="700">{qty}주</text>
            )}
            <text x={centerX + (qty > 1 ? 13 : 2)} y={cy + R + 11} textAnchor="start"
              fontSize={10} fill={downColor} fontWeight="700" fontFamily="Arial, sans-serif">
              {buyLabel}
            </text>
          </g>
        )
      }

      if (sells.length) {
        const qty = sells.reduce((s, m) => s + m.quantity, 0)
        const cy = yHigh - GAP - R
        elements.push(
          <g key={`S-${snapKey}`}>
            <circle cx={centerX} cy={cy} r={R} fill={downColor} opacity={0.92} />
            <text x={centerX} y={cy + 5} textAnchor="middle"
              fontSize={12} fontWeight="bold" fill="#fff" fontFamily="Arial, sans-serif">S</text>
            {qty > 1 && (
              <text x={centerX} y={cy - R - 3} textAnchor="middle"
                fontSize={9} fill={downColor} fontWeight="700">{qty}주</text>
            )}
          </g>
        )
      }
    })

    return (
      <svg
        style={{
          position: 'absolute',
          top: 0, left: 0,
          width: '100%', height: '100%',
          pointerEvents: 'none',
          overflow: 'visible',
        }}
      >
        <g transform={`translate(${c.offset.left}, ${c.offset.top})`}>
          {elements}
        </g>
      </svg>
    )
  }

  // ── 최고가 / 최저가 주석 렌더링 ──────────────────────────────────────
  const renderHighLow = () => {
    const c = coordsRef.current || coords
    if (!c || !highInfo || !lowInfo) return null

    const xAxis = Object.values(c.xAxisMap)[0]
    const yAxis = Object.values(c.yAxisMap)[0]
    if (!xAxis?.scale || !yAxis?.scale) return null

    const bandwidth = xAxis.scale.bandwidth ? xAxis.scale.bandwidth() : 8
    const PAD = 6

    const getX = (key: string) => {
      const cx = (xAxis.scale as (v: string) => number)(key)
      return cx === undefined || isNaN(cx) ? null : cx + bandwidth / 2
    }
    const getY = (price: number) => (yAxis.scale as (v: number) => number)(price)

    const hx = getX(highInfo.key)
    const hy = getY(highInfo.price)
    const lx = getX(lowInfo.key)
    const ly = getY(lowInfo.price)

    const dotStroke = isDark ? '#1e293b' : '#fff'
    const elements: React.JSX.Element[] = []

    if (hx !== null) {
      const labelRight = hx < c.offset.width * 0.75
      const tx = labelRight ? hx + PAD : hx - PAD
      const anchor = labelRight ? 'start' : 'end'
      const pct = parseFloat(highInfo.pctFromHigh)
      const pctStr = pct <= 0 ? `▼${Math.abs(pct)}%` : `▲${pct}%`
      elements.push(
        <g key="high-annotation">
          <circle cx={hx} cy={hy} r={4} fill={upColor} stroke={dotStroke} strokeWidth={1.5} />
          <text x={tx} y={hy - 14} textAnchor={anchor} fontSize={10} fontWeight="700" fill={upColor} fontFamily="Arial, sans-serif">
            {formatPriceAnnotation(highInfo.price, currency)}
          </text>
          <text x={tx} y={hy - 3} textAnchor={anchor} fontSize={9.5} fill="#94a3b8" fontFamily="Arial, sans-serif">
            {highInfo.date}  {pctStr}
          </text>
        </g>
      )
    }

    if (lx !== null) {
      const labelRight = lx < c.offset.width * 0.75
      const tx = labelRight ? lx + PAD : lx - PAD
      const anchor = labelRight ? 'start' : 'end'
      const pct = parseFloat(lowInfo.pctFromLow)
      const pctStr = pct >= 0 ? `▲${pct}%` : `▼${Math.abs(pct)}%`
      elements.push(
        <g key="low-annotation">
          <circle cx={lx} cy={ly} r={4} fill={downColor} stroke={dotStroke} strokeWidth={1.5} />
          <text x={tx} y={ly + 12} textAnchor={anchor} fontSize={10} fontWeight="700" fill={downColor} fontFamily="Arial, sans-serif">
            {formatPriceAnnotation(lowInfo.price, currency)}
          </text>
          <text x={tx} y={ly + 23} textAnchor={anchor} fontSize={9.5} fill="#94a3b8" fontFamily="Arial, sans-serif">
            {lowInfo.date}  {pctStr}
          </text>
        </g>
      )
    }

    return (
      <svg
        style={{
          position: 'absolute',
          top: 0, left: 0,
          width: '100%', height: '100%',
          pointerEvents: 'none',
          overflow: 'visible',
        }}
      >
        <g transform={`translate(${c.offset.left}, ${c.offset.top})`}>
          {elements}
        </g>
      </svg>
    )
  }

  const content = (
    <>
      {/* 헤더 */}
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 1.5, mb: 1.5 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1.5 }}>
          <Typography variant="h6" fontWeight={700}>
            {INTERVAL_TITLES[interval]}{stockName ? ` · ${stockName}` : ''}
          </Typography>
          {onIntervalChange && (
            <ToggleButtonGroup
              size="small"
              exclusive
              value={interval}
              onChange={(_, next: CandleInterval | null) => { if (next && next !== interval) onIntervalChange(next) }}
              aria-label="봉 단위 선택"
            >
              {CHART_INTERVALS.map((iv) => (
                <ToggleButton key={iv.value} value={iv.value} aria-label={iv.label} sx={{ py: 0.25, px: 1.25 }}>
                  {iv.label}
                </ToggleButton>
              ))}
            </ToggleButtonGroup>
          )}
        </Box>
        <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center', flexWrap: 'wrap' }}>
          {MA_DEFS.map((m) => (
            <Box key={m.key} sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
              <Box sx={{ width: 18, height: 2.5, bgcolor: m.color, borderRadius: 1 }} />
              <Typography variant="caption" sx={{ color: m.color, fontWeight: 700, fontSize: '0.72rem' }}>
                {m.label}
              </Typography>
            </Box>
          ))}
          {avgLines.map((l) => {
            const inRange = l.price >= minP && l.price <= maxP
            return (
              <Box key={l.label} sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                <Box sx={{ width: 18, borderTop: `2px dashed ${l.color}` }} />
                <Typography variant="caption" sx={{ color: l.color, fontWeight: 700, fontSize: '0.72rem' }}>
                  {l.label} 평단 {fmtCurrencyValue(l.price, currency)}{inRange ? '' : ' (차트 범위 밖)'}
                </Typography>
              </Box>
            )
          })}
          {chartData.length > 0 && (
            <Typography variant="caption" color="text.secondary">{countLabel(chartData.length, interval)}</Typography>
          )}
        </Box>
      </Box>

      {error && <Alert severity="warning">{error}</Alert>}

      {!error && loading && (
        <Box sx={{ py: 10, display: 'flex', justifyContent: 'center' }}>
          <CircularProgress size={28} aria-label="차트 조회 중" />
        </Box>
      )}

      {!error && !loading && !chartData.length && (
        <Typography variant="body2" color="text.secondary" sx={{ py: 4 }}>
          차트 데이터가 없습니다.
        </Typography>
      )}

      {!error && !loading && chartData.length > 0 && (
        <>
          {/* 캔들 차트 — 오버레이를 위해 position: relative */}
          <Box sx={{ position: 'relative' }}>
            <ResponsiveContainer width="100%" height={360}>
              <ComposedChart data={chartData} margin={{ top: 8, right: 60, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(100,116,139,0.15)" />
                <XAxis dataKey="key" tick={{ fontSize: 11, fill: tickTextColor }}
                  tickLine={false} axisLine={{ stroke: 'rgba(100,116,139,0.2)' }}
                  tickFormatter={(v: string) => tickByKey.get(v) ?? v}
                  interval={xTickInterval} />
                <YAxis domain={[minP, maxP]} tick={{ fontSize: 11, fill: tickTextColor }}
                  tickLine={false} axisLine={false} width={62}
                  tickFormatter={tickFmt} orientation="right" />
                <Tooltip content={<OHLCTooltip currency={currency} upColor={upColor} downColor={downColor} />} />

                {/* 도메인 등록용 투명 Line */}
                <Line dataKey="high" stroke="transparent" dot={false} legendType="none" isAnimationActive={false} />
                <Line dataKey="low"  stroke="transparent" dot={false} legendType="none" isAnimationActive={false} />

                {/* 이동평균선 */}
                <Line type="monotone" dataKey="ma5"   stroke="#ef4444" strokeWidth={1.5} dot={false} connectNulls isAnimationActive={false} />
                <Line type="monotone" dataKey="ma20"  stroke="#22c55e" strokeWidth={1.5} dot={false} connectNulls isAnimationActive={false} />
                <Line type="monotone" dataKey="ma120" stroke="#a855f7" strokeWidth={1.5} dot={false} connectNulls isAnimationActive={false} />

                {/* 보유 평균단가선 (차트 범위 밖이면 숨김, 헤더에 표기) */}
                {avgLines.map((l) => (
                  <ReferenceLine key={l.label} y={l.price} stroke={l.color} strokeDasharray="6 4" strokeWidth={1.5}
                    ifOverflow="hidden" isFront={false}
                    label={{ value: `${l.label} 평단`, position: 'insideTopLeft', fill: l.color, fontSize: 10, fontWeight: 700 }} />
                ))}

                {/* 캔들스틱 레이어 */}
                <Customized
                  component={(props: Record<string, unknown>) =>
                    <CandlestickLayer
                      xAxisMap={props.xAxisMap as Record<string, AxisScale>}
                      yAxisMap={props.yAxisMap as Record<string, AxisScale>}
                      data={chartData}
                      upColor={upColor}
                      downColor={downColor}
                    />
                  }
                />

                {/* 좌표 캡처 — 차트 렌더 후 B/S 및 최고·최저 오버레이용 */}
                <Customized
                  component={(props: Record<string, unknown>) => {
                    const xAxisMap = props.xAxisMap as Record<string, AxisScale>
                    const yAxisMap = props.yAxisMap as Record<string, AxisScale>
                    const offset   = props.offset as { left: number; top: number; width: number; height: number }
                    if (xAxisMap && yAxisMap && offset) {
                      handleCapture({ xAxisMap, yAxisMap, offset })
                    }
                    return null
                  }}
                />
              </ComposedChart>
            </ResponsiveContainer>

            {/* B/S 마커 오버레이 SVG */}
            {renderMarkers()}
            {/* 최고가 / 최저가 주석 오버레이 */}
            {renderHighLow()}
          </Box>

          {/* 거래량 차트 */}
          <Box sx={{ mt: 0.5 }}>
            <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 0.25, pl: 0.5 }}>
              거래량
            </Typography>
            <ResponsiveContainer width="100%" height={70}>
              <BarChart data={chartData} margin={{ top: 0, right: 60, left: 0, bottom: 0 }}>
                <XAxis dataKey="key" hide />
                <YAxis hide />
                <Bar dataKey="volume" maxBarSize={12} isAnimationActive={false}>
                  {chartData.map((item, i) => (
                    <Cell key={i} fill={item.close >= item.open ? upColor : downColor} fillOpacity={0.65} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </Box>
        </>
      )}
    </>
  )

  if (embedded) return <Box>{content}</Box>

  return (
    <Card>
      <CardContent sx={{ p: 3 }}>
        {content}
      </CardContent>
    </Card>
  )
}
