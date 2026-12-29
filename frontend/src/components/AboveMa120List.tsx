import { useCallback, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import {
  Alert, Box, Button, Chip, CircularProgress, Paper, Stack,
  Table, TableBody, TableCell, TableContainer, TableHead, TableRow,
  TableSortLabel, ToggleButton, ToggleButtonGroup, Typography,
} from '@mui/material'
import RefreshIcon from '@mui/icons-material/Refresh'
import TrendingUpIcon from '@mui/icons-material/TrendingUp'
import TrendingDownIcon from '@mui/icons-material/TrendingDown'
import { fetchAboveMa120 } from '../api'
import type { BrokerKey, Ma120ScreenerItem, Ma120ScreenerResponse } from '../types'

type SourceFilter = 'all' | 'holding' | 'watchlist'
type BrokerFilter = 'all' | BrokerKey
type SortKey = 'stock_name' | 'cur_prc' | 'gap_1d_pct' | 'gap_30m_pct'

const SOURCE_META: Record<string, { label: string; color: 'primary' | 'success' | 'secondary' | 'warning' }> = {
  toss: { label: '토스', color: 'primary' },
  namuh: { label: '나무', color: 'success' },
  mirae: { label: '미래', color: 'secondary' },
  watchlist: { label: '관심', color: 'warning' },
}

const fmtKRW = (v: number) => v.toLocaleString('ko-KR')
const fmtGap = (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(2)}%`
const gapColor = (v: number | null) => (v == null || v === 0 ? 'text.secondary' : v > 0 ? '#ef4444' : '#3b82f6')

function sortScreenerItems(items: Ma120ScreenerItem[], sortKey: SortKey, sortDir: 'asc' | 'desc'): Ma120ScreenerItem[] {
  return [...items].sort((a, b) => {
    if (sortKey === 'stock_name') {
      const cmp = a.stock_name.localeCompare(b.stock_name, 'ko-KR')
      return sortDir === 'asc' ? cmp : -cmp
    }
    const av = a[sortKey]
    const bv = b[sortKey]
    if (av == null && bv == null) return 0
    if (av == null) return 1
    if (bv == null) return -1
    return sortDir === 'asc' ? av - bv : bv - av
  })
}

interface PanelProps {
  title: string
  subtitle: string
  icon: ReactNode
  badgeText?: string
  items: Ma120ScreenerItem[]
  sourceChipMode: 'all' | 'brokers'
  emptyText: string
  defaultSortKey: SortKey
  defaultSortDir: 'asc' | 'desc'
  filterValue: string
  filterOptions: { value: string; label: string }[]
  filterAriaLabel: string
  onFilterChange: (next: string) => void
  loading: boolean
  error: string
  onRefresh: () => void
  selectedCode?: string
  onStockClick?: (code: string, name: string) => void
  footerText?: string
}

function ScreenerPanel({
  title,
  subtitle,
  icon,
  badgeText,
  items,
  sourceChipMode,
  emptyText,
  defaultSortKey,
  defaultSortDir,
  filterValue,
  filterOptions,
  filterAriaLabel,
  onFilterChange,
  loading,
  error,
  onRefresh,
  selectedCode,
  onStockClick,
  footerText,
}: PanelProps) {
  const [sortKey, setSortKey] = useState<SortKey>(defaultSortKey)
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>(defaultSortDir)

  const handleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir((prev) => (prev === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortKey(key)
      setSortDir(key === 'stock_name' ? 'asc' : defaultSortDir)
    }
  }

  const sorted = useMemo(() => sortScreenerItems(items, sortKey, sortDir), [items, sortKey, sortDir])

  return (
    <Paper variant="outlined" sx={{ p: { xs: 2, sm: 3 }, borderRadius: 1, boxShadow: 'none' }}>
      <Stack direction={{ xs: 'column', sm: 'row' }} justifyContent="space-between" alignItems={{ xs: 'flex-start', sm: 'center' }} spacing={1.5} sx={{ mb: 2 }}>
        <Box>
          <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
            {icon}
            <Typography variant="subtitle1" fontWeight={700}>{title}</Typography>
            {badgeText && (
              <Chip size="small" color="primary" variant="outlined" label={badgeText} />
            )}
          </Stack>
          <Typography variant="caption" color="text.secondary">{subtitle}</Typography>
        </Box>

        <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
          <ToggleButtonGroup
            size="small"
            exclusive
            value={filterValue}
            onChange={(_, next: string | null) => { if (next) onFilterChange(next) }}
            aria-label={filterAriaLabel}
          >
            {filterOptions.map((opt) => (
              <ToggleButton key={opt.value} value={opt.value}>{opt.label}</ToggleButton>
            ))}
          </ToggleButtonGroup>
          <Button
            size="small"
            variant="outlined"
            startIcon={<RefreshIcon />}
            disabled={loading}
            onClick={onRefresh}
          >
            새로고침
          </Button>
        </Stack>
      </Stack>

      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}

      {loading ? (
        <Stack spacing={1.5} alignItems="center" sx={{ py: 5 }}>
          <CircularProgress size={24} aria-label={`${title} 조회 중`} />
          <Typography variant="caption" color="text.secondary">
            보유·관심종목의 일봉·30분봉 120선을 분석 중입니다… (최초 조회 시 10~20초 소요)
          </Typography>
        </Stack>
      ) : (
        <>
          <TableContainer>
            <Table size="small" sx={{ '& th, & td': { whiteSpace: 'nowrap' } }}>
              <TableHead>
                <TableRow>
                  <TableCell>
                    <TableSortLabel
                      active={sortKey === 'stock_name'}
                      direction={sortKey === 'stock_name' ? sortDir : 'asc'}
                      onClick={() => handleSort('stock_name')}
                    >
                      종목
                    </TableSortLabel>
                  </TableCell>
                  <TableCell>{sourceChipMode === 'brokers' ? '보유 증권사' : '구분'}</TableCell>
                  <TableCell align="right">
                    <TableSortLabel
                      active={sortKey === 'cur_prc'}
                      direction={sortKey === 'cur_prc' ? sortDir : 'desc'}
                      onClick={() => handleSort('cur_prc')}
                    >
                      현재가
                    </TableSortLabel>
                  </TableCell>
                  <TableCell align="right">
                    <TableSortLabel
                      active={sortKey === 'gap_1d_pct'}
                      direction={sortKey === 'gap_1d_pct' ? sortDir : defaultSortDir}
                      onClick={() => handleSort('gap_1d_pct')}
                    >
                      일봉 120선 (이격)
                    </TableSortLabel>
                  </TableCell>
                  <TableCell align="right">
                    <TableSortLabel
                      active={sortKey === 'gap_30m_pct'}
                      direction={sortKey === 'gap_30m_pct' ? sortDir : defaultSortDir}
                      onClick={() => handleSort('gap_30m_pct')}
                    >
                      30분봉 120선 (이격)
                    </TableSortLabel>
                  </TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {sorted.map((item) => {
                  const chips = sourceChipMode === 'brokers' ? item.brokers : item.sources
                  return (
                    <TableRow
                      key={item.stock_code}
                      hover
                      selected={selectedCode === item.stock_code}
                      onClick={() => onStockClick?.(item.stock_code, item.stock_name)}
                      sx={{ cursor: onStockClick ? 'pointer' : 'default' }}
                    >
                      <TableCell>
                        <Stack direction="row" spacing={1} alignItems="center">
                          <Typography variant="body2" fontWeight={700}>{item.stock_name}</Typography>
                          <Typography variant="caption" color="text.secondary">{item.stock_code}</Typography>
                        </Stack>
                      </TableCell>
                      <TableCell>
                        <Stack direction="row" spacing={0.5} flexWrap="wrap">
                          {chips.map((src) => {
                            const meta = SOURCE_META[src] ?? { label: src, color: 'primary' as const }
                            return (
                              <Chip
                                key={src}
                                size="small"
                                label={meta.label}
                                color={meta.color}
                                variant="outlined"
                                sx={{ height: 20, fontSize: '0.68rem' }}
                              />
                            )
                          })}
                        </Stack>
                      </TableCell>
                      <TableCell align="right">
                        <Typography variant="body2" fontWeight={700}>{fmtKRW(item.cur_prc)}원</Typography>
                      </TableCell>
                      <TableCell align="right">
                        {item.ma120_1d != null && item.gap_1d_pct != null ? (
                          <>
                            <Typography variant="body2">{fmtKRW(item.ma120_1d)}원</Typography>
                            <Typography variant="caption" sx={{ color: gapColor(item.gap_1d_pct), fontWeight: 700 }}>
                              {fmtGap(item.gap_1d_pct)}
                            </Typography>
                          </>
                        ) : (
                          <Typography variant="caption" color="text.secondary">-</Typography>
                        )}
                      </TableCell>
                      <TableCell align="right">
                        <Typography variant="body2">{fmtKRW(item.ma120_30m)}원</Typography>
                        <Typography variant="caption" sx={{ color: gapColor(item.gap_30m_pct), fontWeight: 700 }}>
                          {fmtGap(item.gap_30m_pct)}
                        </Typography>
                      </TableCell>
                    </TableRow>
                  )
                })}
                {sorted.length === 0 && !error && (
                  <TableRow>
                    <TableCell colSpan={5}>
                      <Typography variant="body2" color="text.secondary" sx={{ py: 2, textAlign: 'center' }}>
                        {emptyText}
                      </Typography>
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          </TableContainer>

          {footerText && (
            <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1.5 }}>
              {footerText}
            </Typography>
          )}
        </>
      )}
    </Paper>
  )
}

interface Props {
  selectedCode?: string
  onStockClick?: (code: string, name: string) => void
}

export default function AboveMa120List({ selectedCode, onStockClick }: Props) {
  const [data, setData] = useState<Ma120ScreenerResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [aboveFilter, setAboveFilter] = useState<SourceFilter>('all')
  const [belowFilter, setBelowFilter] = useState<BrokerFilter>('all')

  const load = useCallback(async (refresh = false) => {
    setLoading(true)
    setError('')
    try {
      const res = await fetchAboveMa120(refresh)
      setData(res)
    } catch (err) {
      setError(err instanceof Error ? err.message : '120선 종목 조회에 실패했습니다.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load(false)
  }, [load])

  const aboveFiltered = useMemo(() => {
    const items = data?.items ?? []
    return items.filter((item) => {
      if (aboveFilter === 'holding') return item.is_holding
      if (aboveFilter === 'watchlist') return item.is_watchlist
      return true
    })
  }, [data, aboveFilter])

  const belowFiltered = useMemo(() => {
    const items = data?.holdings_below_30m ?? []
    return items.filter((item) => (belowFilter === 'all' ? true : item.brokers.includes(belowFilter)))
  }, [data, belowFilter])

  const aboveFooter = data
    ? `기준: ${data.scanned_at}${data.cached ? ' · 캐시(5분)' : ''}`
      + (data.insufficient_count > 0 ? ` · 데이터 부족(120봉 미만) ${data.insufficient_count}건` : '')
      + (data.error_count > 0 ? ` · 조회 실패 ${data.error_count}건` : '')
    : undefined

  const belowFooter = data
    ? `기준: ${data.scanned_at}${data.cached ? ' · 캐시(5분)' : ''}`
      + (data.holding_insufficient_count > 0 ? ` · 데이터 부족(30분봉 120봉 미만) ${data.holding_insufficient_count}건` : '')
      + (data.error_count > 0 ? ` · 조회 실패 ${data.error_count}건` : '')
    : undefined

  return (
    <Stack spacing={3}>
      <ScreenerPanel
        title="일봉 · 30분봉 120선 상회 종목"
        subtitle="DB 보유종목(나무·토스·미래에셋) 및 관심종목 중 일봉 120일선 · 30분봉 120선 모두 상회"
        icon={<TrendingUpIcon fontSize="small" color="error" />}
        badgeText={data ? `${aboveFiltered.length} / ${data.total_candidates}종목` : undefined}
        items={aboveFiltered}
        sourceChipMode="all"
        emptyText="조건(일봉 120일선 · 30분봉 120선 모두 상회)을 충족하는 종목이 없습니다."
        defaultSortKey="gap_1d_pct"
        defaultSortDir="desc"
        filterValue={aboveFilter}
        filterOptions={[
          { value: 'all', label: '전체' },
          { value: 'holding', label: '보유' },
          { value: 'watchlist', label: '관심' },
        ]}
        filterAriaLabel="상회 종목 구분 필터"
        onFilterChange={(v) => setAboveFilter(v as SourceFilter)}
        loading={loading}
        error={error}
        onRefresh={() => void load(true)}
        selectedCode={selectedCode}
        onStockClick={onStockClick}
        footerText={aboveFooter}
      />

      <ScreenerPanel
        title="보유종목 30분봉 120선 하회 종목"
        subtitle="DB 보유종목(나무·토스·미래에셋) 중 현재가가 30분봉 120선 아래로 떨어진 종목"
        icon={<TrendingDownIcon fontSize="small" color="primary" />}
        badgeText={data ? `${belowFiltered.length} / ${data.holding_candidates}종목` : undefined}
        items={belowFiltered}
        sourceChipMode="brokers"
        emptyText="30분봉 120선 아래로 떨어진 보유종목이 없습니다."
        defaultSortKey="gap_30m_pct"
        defaultSortDir="asc"
        filterValue={belowFilter}
        filterOptions={[
          { value: 'all', label: '전체' },
          { value: 'toss', label: '토스' },
          { value: 'namuh', label: '나무' },
          { value: 'mirae', label: '미래' },
        ]}
        filterAriaLabel="하회 보유종목 증권사 필터"
        onFilterChange={(v) => setBelowFilter(v as BrokerFilter)}
        loading={loading}
        error={error}
        onRefresh={() => void load(true)}
        selectedCode={selectedCode}
        onStockClick={onStockClick}
        footerText={belowFooter}
      />
    </Stack>
  )
}
