import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { Alert, Box, Button, Paper, TextField, Typography } from '@mui/material'
import LockIcon from '@mui/icons-material/Lock'
import { fetchAuthStatus, login as apiLogin, logout as apiLogout } from './api'

// 인증 미들웨어의 세션 만료 401만 로그인 화면으로 전환한다.
const AUTH_REQUIRED_EVENT = 'auth:required'

/** window.fetch 를 감싸 관리자 세션 만료 응답만 감지한다. main.tsx 에서 1회 호출. */
export function installAuthInterceptor() {
  const original = window.fetch.bind(window)
  window.fetch = async (input, init) => {
    const res = await original(input, init)
    if (res.status === 401) {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const path = new URL(url, window.location.origin)
      const body = await res.clone().json().catch(() => null)
      if (
        path.origin === window.location.origin
        && !path.pathname.startsWith('/api/auth/')
        && body?.detail === '로그인이 필요합니다.'
      ) {
        window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT))
      }
    }
    return res
  }
}

interface AuthState {
  loading: boolean
  configured: boolean
  authenticated: boolean
  login: (password: string) => Promise<void>
  logout: () => Promise<void>
}

const AuthContext = createContext<AuthState | null>(null)

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [loading, setLoading] = useState(true)
  const [configured, setConfigured] = useState(true)
  const [authenticated, setAuthenticated] = useState(false)

  useEffect(() => {
    fetchAuthStatus()
      .then((s) => { setConfigured(s.configured); setAuthenticated(s.authenticated) })
      .catch(() => setAuthenticated(false))
      .finally(() => setLoading(false))
    const onRequired = () => setAuthenticated(false)
    window.addEventListener(AUTH_REQUIRED_EVENT, onRequired)
    return () => window.removeEventListener(AUTH_REQUIRED_EVENT, onRequired)
  }, [])

  const login = useCallback(async (password: string) => {
    await apiLogin(password)
    setAuthenticated(true)
  }, [])

  const logout = useCallback(async () => {
    await apiLogout().catch(() => { /* 쿠키 삭제 실패해도 화면은 잠근다 */ })
    setAuthenticated(false)
  }, [])

  return (
    <AuthContext.Provider value={{ loading, configured, authenticated, login, logout }}>
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider')
  return ctx
}

function LoginPanel() {
  const { configured, login } = useAuth()
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setSubmitting(true)
    setError(null)
    try {
      await login(password)
      setPassword('')
    } catch (err) {
      setError(err instanceof Error ? err.message : '로그인 실패')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Box sx={{ display: 'flex', justifyContent: 'center', pt: 10, px: 2 }}>
      <Paper component="form" onSubmit={handleSubmit} sx={{ p: 4, width: '100%', maxWidth: 360 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 2 }}>
          <LockIcon color="primary" />
          <Typography variant="h6" fontWeight={700}>관리자 로그인</Typography>
        </Box>
        {!configured && (
          <Alert severity="warning" sx={{ mb: 2 }}>
            서버에 APP_PASSWORD 가 설정되지 않아 개인 메뉴가 잠겨 있습니다.
          </Alert>
        )}
        <TextField
          type="password"
          label="비밀번호"
          autoComplete="current-password"
          fullWidth
          autoFocus
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          disabled={!configured || submitting}
          sx={{ mb: 2 }}
        />
        {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
        <Button type="submit" variant="contained" fullWidth disabled={!configured || submitting || !password}>
          로그인
        </Button>
      </Paper>
    </Box>
  )
}

/** 로그인 전에는 자식(개인 화면)을 마운트하지 않고 로그인 화면을 보여준다. */
export function RequireAuth({ children }: { children: React.ReactNode }) {
  const { loading, authenticated } = useAuth()
  if (loading) return null
  return authenticated ? <>{children}</> : <LoginPanel />
}
