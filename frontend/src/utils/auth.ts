import { createContext, useContext } from 'react'

// The backend (backend/auth.py) owns the account and the session. The browser only holds an
// HttpOnly cookie it can't read, so the signed-in state always comes from /api/auth/status.
export type AuthStatus = { configured: boolean; authenticated: boolean; username: string | null }

export type AuthContextValue = {
  status: AuthStatus | null
  error: string
  refresh: () => Promise<AuthStatus | null>
  setStatus: (status: AuthStatus) => void
}

export const AuthContext = createContext<AuthContextValue | null>(null)

const request = async (path: string, body?: unknown) => {
  const res = await fetch(`/api/auth/${path}`, {
    method: body === undefined && path === 'status' ? 'GET' : 'POST',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (res.status === 204) return null
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    const detail = typeof data?.detail === 'string' ? data.detail : `Request failed (${res.status})`
    throw new Error(detail)
  }
  return data
}

export const fetchStatus = () => request('status') as Promise<AuthStatus>
export const createAccount = (username: string, password: string) =>
  request('setup', { username, password }) as Promise<AuthStatus>
export const signIn = (username: string, password: string) =>
  request('login', { username, password }) as Promise<AuthStatus>
export const signOut = () => request('logout', {})

// A 401 from any API call means the session expired or was reset: go back to the login page.
export const redirectIfUnauthorized = (res: Response) => {
  if (res.status === 401) window.location.assign('/login')
}

export const useAuth = () => {
  const value = useContext(AuthContext)
  if (!value) throw new Error('useAuth must be used inside AuthProvider')
  return value
}
