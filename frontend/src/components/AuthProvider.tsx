import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { AuthContext, fetchStatus, type AuthStatus } from '../utils/auth'

// Loads the signed-in state from the backend once, and lets pages refresh or replace it.
export const AuthProvider = ({ children }: { children: ReactNode }) => {
  const [status, setStatus] = useState<AuthStatus | null>(null)
  const [error, setError] = useState('')

  const refresh = useCallback(async () => {
    try {
      const next = await fetchStatus()
      setStatus(next)
      setError('')
      return next
    } catch {
      setError('Could not reach the backend. Is it running?')
      return null
    }
  }, [])

  // Initial load: state is set only after the fetch resolves, never synchronously in the effect.
  useEffect(() => {
    let active = true
    fetchStatus()
      .then((next) => { if (active) { setStatus(next); setError('') } })
      .catch(() => { if (active) setError('Could not reach the backend. Is it running?') })
    return () => { active = false }
  }, [])

  return <AuthContext.Provider value={{ status, error, refresh, setStatus }}>{children}</AuthContext.Provider>
}
