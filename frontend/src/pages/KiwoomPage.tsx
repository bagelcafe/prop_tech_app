import { useState, useCallback, useRef } from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  Container, Box, Typography, Button, Fade,
  Alert, Snackbar, Chip, Card, CardContent, Divider,
  Grid,
} from '@mui/material'
import { ThemeProvider, createTheme } from '@mui/material/styles'
import ShowChartIcon from '@mui/icons-material/ShowChart'
import SearchIcon from '@mui/icons-material/Search'
import TrendingUpIcon from '@mui/icons-material/TrendingUp'
import TrendingDownIcon from '@mui/icons-material/TrendingDown'
import TrendingFlatIcon from '@mui/icons-material/TrendingFlat'
import StarIcon from '@mui/icons-material/Star'
import StarBorderIcon from '@mui/icons-material/StarBorder'
import AutocompleteInput from '../components/AutocompleteInput'
import KiwoomChart from '../components/KiwoomChart'
import TradeInputDialog from '../components/TradeInputDialog'
import TradeEditDialog from '../components/TradeEditDialog'
import TradeHistoryTable from '../components/TradeHistoryTable'
import WatchlistTable from '../components/WatchlistTable'
import BrokerHoldingsList, { HOLDING_BROKER_COLORS, HOLDING_BROKER_LABELS } from '../components/BrokerHoldingsList'
import type { BrokerHoldingRow } from '../components/BrokerHoldingsList'
import { searchTossStocks, fetchTossStock, fetchTossCandles, fetchTrades, addTrade, deleteTrade, updateTrade, fetchWatchlist, addToWatchlist, removeFromWatchlist } from '../api'
import type { CandleInterval, TossCandle, TossStockData } from '../api'
import type { Trade } from '../types'
import { useEffect, useMemo } from 'react'

// 키움 페이지 전용 라이트 테마
const lightTheme = createTheme({
  palette: {
    mode: 'light',
    primary: { main: '#2563eb', light: '#3b82f6', dark: '#1d4ed8' },
    secondary: { main: '#7c3aed' },
    background: { default: '#f1f5f9', paper: '#ffffff' },
    text: { primary: '#0f172a', secondary: '#475569' },
    error: { main: '#dc2626' },
    success: { main: '#16a34a' },
    divider: 'rgba(15, 23, 42, 0.1)',
  },
  typography: {
    fontFamily: '"Inter", "Roboto", "Helvetica", "Arial", sans-serif',
    h4: { fontWeight: 800, letterSpacing: '-0.02em' },
    h5: { fontWeight: 700 },
    h6: { fontWeight: 600 },
  },
  shape: { borderRadius: 12 },
  components: {
    MuiCard: {
      styleOverrides: {
        root: {
          backgroundImage: 'none',
          boxShadow: '0 1px 3px rgba(0,0,0,0.08), 0 1px 2px rgba(0,0,0,0.06)',
          border: '1px solid rgba(15,23,42,0.08)',
        },
      },
    },
    MuiButton: {
      styleOverrides: { root: { textTransform: 'none', fontWeight: 600, borderRadius: 8 } },
    },
    MuiTextField: {
      styleOverrides: { root: { '& .MuiOutlinedInput-root': { borderRadius: 8, backgroundColor: '#ffffff' } } },
    },
    MuiChip: { styleOverrides: { root: { fontWeight: 600 } } },
    MuiPaper: {
      styleOverrides: {
        root: {
          backgroundImage: 'none',
          boxShadow: '0 4px 16px rgba(0,0,0,0.12)',
        },
      },
    },
  },
})

const fmt = (value: string | number | null | undefined) => {
  if (value == null || value === '') return '-'
  const number = Number(value)
  return Number.isFinite(number) ? new Intl.NumberFormat('ko-KR').format(number) : '-'
}

export default function KiwoomPage() {
  const [searchParams] = useSearchParams()
  const [loading, setLoading] = useState(false)
  const [data, setData] = useState<TossStockData | null>(null)
  const [candles, setCandles] = useState<TossCandle[]>([])
  const [dailyCandles, setDailyCandles] = useState<TossCandle[]>([])
  const [interval, setInterval] = useState<CandleInterval>('1d')
  const [chartLoading, setChartLoading] = useState(false)
  const [chartError, setChartError] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [pendingCode, setPendingCode] = useState('')
  const requestId = useRef(0)

  // 매매이력 상태
  const [trades, setTrades] = useState<Trade[]>([])
  const [tradesLoading, setTradesLoading] = useState(false)
  const [tradeDialogOpen, setTradeDialogOpen] = useState(false)
  const [editingTrade, setEditingTrade] = useState<Trade | null>(null)
  const [tradeToast, setTradeToast] = useState<{ open: boolean; message: string; severity: 'success' | 'error' }>({
    open: false,
    message: '',
    severity: 'success',
  })

  // 관심종목 상태
  const [watchlistCodes, setWatchlistCodes] = useState<Set<string>>(new Set())
  const [watchlistRefresh, setWatchlistRefresh] = useState(0)

  // 나무·토스 보유종목 (차트 평균단가선용)
  const [holdingRows, setHoldingRows] = useState<BrokerHoldingRow[]>([])

  const loadWatchlistCodes = async () => {
    try {
      const res = await fetchWatchlist()
      setWatchlistCodes(new Set(res.items.map((i) => i.stock_code)))
    } catch { /* silent */ }
  }

  useEffect(() => { void loadWatchlistCodes() }, [])

  const handleSelect = (code: string) => {
    setPendingCode(code)
  }

  const loadTrades = useCallback(async (code: string) => {
    setTradesLoading(true)
    try {
      const result = await fetchTrades(code)
      if (currentCode.current === code) setTrades(result)
    } catch (e) {
      if (currentCode.current === code) setError(e instanceof Error ? e.message : '매매이력 조회 실패')
    } finally {
      if (currentCode.current === code) setTradesLoading(false)
    }
  }, [])

  // 보유종목 동기화 후: 관심종목(보유 중복 삭제)·현재 종목 매매이력(신규 체결) 재조회.
  // BrokerHoldingsList의 load 의존성이므로 참조가 바뀌지 않도록 현재 종목은 ref로 읽는다.
  const currentCode = useRef<string | undefined>(undefined)
  currentCode.current = data?.stock.symbol
  const handleHoldingsSynced = useCallback(({ watchlistRemoved, tradesInserted }: { watchlistRemoved: number; tradesInserted: number }) => {
    if (watchlistRemoved) {
      setWatchlistRefresh((v) => v + 1)
      void loadWatchlistCodes()
    }
    if (tradesInserted && currentCode.current) void loadTrades(currentCode.current)
  }, [loadTrades])

  const loadStock = async (code: string) => {
    const id = ++requestId.current
    setPendingCode(code)
    setLoading(true)
    setError(null)
    setData(null)
    setCandles([])
    setDailyCandles([])
    setChartError('')
    setChartLoading(false)
    setInterval('1d')
    setTrades([])
    setTradesLoading(false)
    const [stock, chart, tradeResult] = await Promise.allSettled([
      fetchTossStock(code),
      fetchTossCandles(code, '1d'),
      fetchTrades(code),
    ])
    if (id !== requestId.current) return
    if (stock.status === 'fulfilled') {
      setData(stock.value)
    } else {
      setError(stock.reason instanceof Error ? stock.reason.message : '종목 조회 실패')
    }
    if (chart.status === 'fulfilled') {
      setCandles(chart.value)
      setDailyCandles(chart.value)
    } else {
      setChartError(chart.reason instanceof Error ? chart.reason.message : '차트 조회 실패')
    }
    if (tradeResult.status === 'fulfilled') {
      setTrades(tradeResult.value)
    } else if (stock.status === 'fulfilled') {
      setError(tradeResult.reason instanceof Error ? tradeResult.reason.message : '매매이력 조회 실패')
    }
    setLoading(false)
  }

  const handleSearch = () => {
    if (!pendingCode) { setError('종목을 선택하거나 6자리 코드를 입력하세요.'); return }
    void loadStock(pendingCode)
  }

  const handleIntervalChange = async (next: CandleInterval) => {
    if (!data || next === interval) return
    const id = ++requestId.current
    setInterval(next)
    setChartLoading(true)
    setChartError('')
    try {
      const chart = await fetchTossCandles(data.stock.symbol, next)
      if (id !== requestId.current) return
      setCandles(chart)
      if (next === '1d') setDailyCandles(chart)
    } catch (e) {
      if (id !== requestId.current) return
      setCandles([])
      setChartError(e instanceof Error ? e.message : '차트 조회 실패')
    } finally {
      if (id === requestId.current) setChartLoading(false)
    }
  }

  const handleAddTrade = async (trade: Parameters<typeof addTrade>[0]) => {
    await addTrade(trade)
    // 매매 이력 추가 시 자동으로 관심종목에 추가
    if (trade.stock_code && trade.stock_name) {
      try {
        await addToWatchlist(trade.stock_code, trade.stock_name)
        setWatchlistCodes((prev) => new Set(prev).add(trade.stock_code))
        setWatchlistRefresh((v) => v + 1)
      } catch { /* silent */ }
    }
  }

  const handleDeleteTrade = async (id: number) => {
    await deleteTrade(id)
    if (data?.stock.symbol) await loadTrades(data.stock.symbol)
  }

  const handleUpdateTrade = async (id: number, payload: { quantity: number; price: number; amount: number; trade_date: string }) => {
    await updateTrade(id, payload)
    if (data?.stock.symbol) await loadTrades(data.stock.symbol)
  }

  const handleToggleWatchlist = async () => {
    if (!data?.stock) return
    const code = data.stock.symbol
    const name = data.stock.name
    if (watchlistCodes.has(code)) {
      await removeFromWatchlist(code)
      setWatchlistCodes((prev) => { const s = new Set(prev); s.delete(code); return s })
    } else {
      await addToWatchlist(code, name)
      setWatchlistCodes((prev) => new Set(prev).add(code))
    }
    setWatchlistRefresh((v) => v + 1)
  }

  const handleWatchlistStockClick = (code: string) => { void loadStock(code) }

  useEffect(() => {
    const code = searchParams.get('code')
    if (code && /^[A-Z0-9]{6}$/.test(code) && code !== data?.stock.symbol) {
      handleWatchlistStockClick(code)
    }
  }, [searchParams])

  const info = data?.stock
  const avgLines = useMemo(() => holdingRows
    .filter((r) => r.code === info?.symbol && r.avgPrice > 0)
    .map((r) => ({ label: HOLDING_BROKER_LABELS[r.broker], price: r.avgPrice, color: HOLDING_BROKER_COLORS[r.broker] })),
  [holdingRows, info?.symbol])
  const quoteDate = data?.price?.timestamp?.slice(0, 10)
  const currentPrice = data?.price?.lastPrice ? Number(data.price.lastPrice) : null
  const currentCandle = dailyCandles.find((candle) => candle.date === quoteDate)
  const previousCandle = quoteDate ? [...dailyCandles].reverse().find((candle) => candle.date < quoteDate) : undefined
  const previousClose = previousCandle ? Number(previousCandle.close) : null
  const change = currentPrice != null && Number.isFinite(currentPrice) && previousClose != null && Number.isFinite(previousClose) && previousClose > 0
    ? currentPrice - previousClose : null
  const changeRate = change != null && previousClose ? (change / previousClose) * 100 : null
  const direction = change != null && change > 0 ? 'up' : change != null && change < 0 ? 'down' : 'flat'
  // 한국 주식 컨벤션: 상승=빨강, 하락=파랑
  const priceColor = { up: '#e11d48', down: '#2563eb', flat: '#64748b' }[direction]
  const PriceIcon = direction === 'up' ? TrendingUpIcon : direction === 'down' ? TrendingDownIcon : TrendingFlatIcon

  const metrics = info ? [
    ['시가', fmt(currentCandle?.open)],
    ['고가', fmt(currentCandle?.high)],
    ['저가', fmt(currentCandle?.low)],
    ['거래량', fmt(currentCandle?.volume)],
    ['시장', info.market || '-'],
    ['종목 유형', info.securityType || '-'],
    ['상장일', info.listDate || '-'],
    ['발행주식수', fmt(info.sharesOutstanding)],
  ] : []

  return (
    <ThemeProvider theme={lightTheme}>
    <Box sx={{ bgcolor: 'background.default', minHeight: '100%' }}>
    <Container maxWidth="xl" sx={{ py: 4 }}>
      {/* Hero */}
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', mb: 4 }}>
        <Box>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 0.5 }}>
            <ShowChartIcon sx={{ color: 'primary.main', fontSize: 32 }} />
            <Typography variant="h4">국내 주식 정보</Typography>
          </Box>
          <Typography variant="body1" color="text.secondary">
            토스증권 API 기반 주식 데이터
          </Typography>
        </Box>

      </Box>

      {/* Watchlist Table */}
      <WatchlistTable onStockClick={handleWatchlistStockClick} refreshTrigger={watchlistRefresh} />

      {/* 나무·토스 국내 보유종목 — 선택 시 아래 차트·매매이력 표시 */}
      <BrokerHoldingsList onStockClick={handleWatchlistStockClick} onRowsLoaded={setHoldingRows} selectedCode={info?.symbol} onSynced={handleHoldingsSynced} />

      {/* Search */}
      <Card sx={{ mb: 3, overflow: 'visible' }}>
        <CardContent sx={{ overflow: 'visible' }}>
          <Box sx={{ display: 'flex', gap: 1.5, flexWrap: 'wrap', alignItems: 'flex-end' }}>
            <Box sx={{ flex: 1, minWidth: 280, maxWidth: 560 }}>
              <Typography variant="caption" color="text.secondary" display="block" mb={0.5}>
                종목 검색
              </Typography>
              <AutocompleteInput
                placeholder="종목명 또는 6자리 코드 (예: 삼성전자, 005930)"
                fetchSuggestions={async (q) => {
                  if (/^[A-Z0-9]{6}$/.test(q.toUpperCase())) return [{ label: q.toUpperCase(), value: q.toUpperCase() }]
                  try {
                    const results = await searchTossStocks(q, 'kr')
                    return results.map((r) => ({ label: r.name, value: r.symbol, extra: r.symbol }))
                  } catch (e) {
                    setError(e instanceof Error ? e.message : '종목 검색 실패')
                    throw e
                  }
                }}
                onSelect={(value) => handleSelect(value)}
                disabled={loading}
                minLength={1}
              />
            </Box>
            <Button
              variant="contained"
              size="large"
              startIcon={<SearchIcon />}
              onClick={handleSearch}
              disabled={loading || !pendingCode}
              sx={{ height: 56, minWidth: 100 }}
            >
              {loading ? '조회 중…' : '검색'}
            </Button>
          </Box>
        </CardContent>
      </Card>

      {loading && (
        <Box sx={{ textAlign: 'center', py: 8 }}>
          <Typography color="text.secondary">시장 데이터를 불러오는 중…</Typography>
        </Box>
      )}

      {!loading && data && info && (
        <Fade in>
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
            {/* Info Card */}
            <Card>
              <CardContent sx={{ p: 3 }}>
                <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', mb: 2 }}>
                  <Box>
                    <Typography variant="h5" fontWeight={800} mb={0.5}>{info.name}</Typography>
                    <Chip label={info.symbol} size="small"
                      sx={{ fontFamily: 'monospace', bgcolor: 'action.selected', fontSize: '0.75rem' }} />
                  </Box>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                    <Button
                      size="small"
                      variant={watchlistCodes.has(info.symbol) ? 'contained' : 'outlined'}
                      color="warning"
                      startIcon={watchlistCodes.has(info.symbol) ? <StarIcon /> : <StarBorderIcon />}
                      onClick={handleToggleWatchlist}
                      sx={{ fontSize: '0.75rem' }}
                    >
                      {watchlistCodes.has(info.symbol) ? '관심종목' : '관심추가'}
                    </Button>
                    <PriceIcon sx={{ color: priceColor, fontSize: 36 }} />
                  </Box>
                </Box>
                <Divider sx={{ my: 2 }} />
                <Typography variant="h4" sx={{ color: priceColor, fontWeight: 800, mb: 0.5 }}>
                  {data.price ? `₩${fmt(data.price.lastPrice)}` : '시세 없음'}
                </Typography>
                <Box sx={{ display: 'flex', gap: 1 }}>
                  <Typography variant="body1" sx={{ color: priceColor, fontWeight: 600 }}>
                    {change == null ? '-' : `${change > 0 ? '+' : ''}${fmt(change)}`}
                  </Typography>
                  <Typography variant="body1" sx={{ color: priceColor, fontWeight: 600 }}>
                    {changeRate == null ? '' : `(${changeRate > 0 ? '+' : ''}${changeRate.toFixed(2)}%)`}
                  </Typography>
                </Box>
                <Divider sx={{ my: 2 }} />
                <Grid container spacing={2}>
                  {metrics.map(([label, value]) => (
                    <Grid item xs={6} sm={3} key={label}>
                      <Typography variant="caption" color="text.secondary" display="block">{label}</Typography>
                      <Typography variant="body2" fontWeight={600}>{value}</Typography>
                    </Grid>
                  ))}
                </Grid>
              </CardContent>
            </Card>

            {/* Chart */}
            <KiwoomChart candles={candles} currency={info.currency} stockName={info.name} isUp={(change ?? 0) >= 0}
              interval={interval} onIntervalChange={handleIntervalChange} loading={chartLoading} error={chartError}
              trades={trades} avgLines={avgLines} />

            {/* 매매이력 */}
            <TradeHistoryTable
              trades={trades}
              loading={tradesLoading}
              onEdit={setEditingTrade}
              onDelete={handleDeleteTrade}
              onAddClick={() => setTradeDialogOpen(true)}
            />
          </Box>
        </Fade>
      )}

      {/* 매매이력 입력 다이얼로그 */}
      <TradeInputDialog
        open={tradeDialogOpen}
        onClose={() => setTradeDialogOpen(false)}
        defaultStockCode={data?.stock.symbol}
        defaultStockName={data?.stock.name}
        onAdd={handleAddTrade}
        onSaved={() => { if (data?.stock.symbol) void loadTrades(data.stock.symbol) }}
        onSaveResult={(ok, message) => setTradeToast({ open: true, message, severity: ok ? 'success' : 'error' })}
      />

      <TradeEditDialog
        open={!!editingTrade}
        trade={editingTrade}
        onClose={() => setEditingTrade(null)}
        onUpdate={handleUpdateTrade}
        onSaved={() => { if (data?.stock.symbol) void loadTrades(data.stock.symbol) }}
        onSaveResult={(ok, message) => setTradeToast({ open: true, message, severity: ok ? 'success' : 'error' })}
      />

      {!loading && !data && !error && (
        <Box sx={{
          textAlign: 'center', py: 10,
          border: '2px dashed', borderColor: 'divider', borderRadius: 3,
        }}>
          <ShowChartIcon sx={{ fontSize: 64, mb: 2, opacity: 0.2 }} />
          <Typography variant="h6" color="text.secondary">종목명 또는 코드를 검색하세요</Typography>
        </Box>
      )}

      <Snackbar open={!!error} autoHideDuration={5000} onClose={() => setError(null)}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}>
        <Alert severity="error" onClose={() => setError(null)}>{error}</Alert>
      </Snackbar>

      <Snackbar
        open={tradeToast.open}
        autoHideDuration={3200}
        onClose={() => setTradeToast((prev) => ({ ...prev, open: false }))}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
      >
        <Alert
          severity={tradeToast.severity}
          onClose={() => setTradeToast((prev) => ({ ...prev, open: false }))}
          variant="filled"
        >
          {tradeToast.message}
        </Alert>
      </Snackbar>
    </Container>
    </Box>
    </ThemeProvider>
  )
}
