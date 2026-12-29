import { Routes, Route } from 'react-router-dom'
import { Box } from '@mui/material'
import AppShell from './components/AppShell'
import RealEstatePage from './pages/RealEstatePage'
import KiwoomPage from './pages/KiwoomPage'
import TossPage from './pages/TossPage'
import ConditionSearchPage from './pages/ConditionSearchPage'
import StatsPage from './pages/StatsPage'
import AssetsPage from './pages/AssetsPage'
import OverseasAssetsPage from './pages/OverseasAssetsPage'
import NamuTokenHistoryPage from './pages/NamuTokenHistoryPage'
import { RequireAuth } from './auth'

export default function App() {
  return (
    <Box sx={{ display: 'flex', minHeight: '100vh', bgcolor: 'background.default' }}>
      <AppShell>
        <Routes>
          <Route path="/" element={<RealEstatePage />} />
          <Route path="/kiwoom" element={<RequireAuth><KiwoomPage /></RequireAuth>} />
          <Route path="/kiwoom/conditions" element={<RequireAuth><ConditionSearchPage /></RequireAuth>} />
          <Route path="/toss" element={<RequireAuth><TossPage /></RequireAuth>} />
          <Route path="/namu/token-history" element={<RequireAuth><NamuTokenHistoryPage /></RequireAuth>} />
          <Route path="/assets" element={<RequireAuth><AssetsPage /></RequireAuth>} />
          <Route path="/assets/overseas" element={<RequireAuth><OverseasAssetsPage /></RequireAuth>} />
          <Route path="/stats" element={<RequireAuth><StatsPage /></RequireAuth>} />
        </Routes>
      </AppShell>
    </Box>
  )
}
