import { useCallback, useEffect, useState } from 'react'
import {
  Alert, Box, Button, Card, CardContent, Container, Table, TableBody,
  TableCell, TableContainer, TableHead, TableRow, Typography,
} from '@mui/material'
import RefreshIcon from '@mui/icons-material/Refresh'
import { fetchNamuTokenHistory } from '../api'
import type { NamuTokenHistoryItem } from '../api'

const reasons: Record<NamuTokenHistoryItem['reason'], string> = {
  initial: '최초 요청 또는 서버 재시작 후',
  expired: '캐시 만료',
  invalidated: '기존 토큰 무효',
}

export default function NamuTokenHistoryPage() {
  const [items, setItems] = useState<NamuTokenHistoryItem[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      setItems(await fetchNamuTokenHistory())
    } catch (e) {
      setError(e instanceof Error ? e.message : '발급 이력을 조회하지 못했습니다.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  return (
    <Container maxWidth="lg" sx={{ py: 4 }}>
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 2, mb: 3 }}>
        <Typography variant="h4">나무 토큰 발급 이력</Typography>
        <Button startIcon={<RefreshIcon />} onClick={() => void load()} disabled={loading}>새로고침</Button>
      </Box>
      <Alert severity="info" sx={{ mb: 2 }}>
        이 기능 적용 후 이 서버에서 성공한 접근토큰 발급만 기록합니다. 이전 이력과 다른 서버·프로그램의 발급은 표시되지 않습니다.
        127.0.0.1은 이 서버에서 기록했다는 식별 표식이며 실제 접속 IP가 아닙니다. 시각은 한국 시간입니다.
      </Alert>
      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
      <Card><CardContent>
        <TableContainer>
          <Table size="small">
            <TableHead><TableRow><TableCell>발급 시각 (KST)</TableCell><TableCell>발급 계기</TableCell><TableCell>발급 출처 (표식)</TableCell><TableCell>공인 IP</TableCell></TableRow></TableHead>
            <TableBody>
              {items.map((item, index) => (
                <TableRow key={`${item.issued_at}-${index}`}>
                  <TableCell>{item.issued_at}</TableCell><TableCell>{reasons[item.reason]}</TableCell><TableCell>이 서버 ({item.origin ?? '127.0.0.1'})</TableCell><TableCell>{item.ip ?? '미확인'}</TableCell>
                </TableRow>
              ))}
              {!loading && !error && items.length === 0 && <TableRow><TableCell colSpan={4}>기록된 발급 이력이 없습니다.</TableCell></TableRow>}
            </TableBody>
          </Table>
        </TableContainer>
      </CardContent></Card>
    </Container>
  )
}
