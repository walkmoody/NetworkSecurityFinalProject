import { useState, type SubmitEvent } from 'react'
import { Navigate, useNavigate } from 'react-router'
import { createAccount, signIn, useAuth } from '../utils/auth'

const inputClass = 'px-3 py-2 rounded-md bg-white focus:outline-none focus:ring-2 focus:ring-blue-500'

export const Login = () => {
  const { status, error: backendError, setStatus } = useAuth()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const navigate = useNavigate()

  if (status?.authenticated) return <Navigate to='/home' replace />
  if (!status) {
    return (
      <div className='flex items-center justify-center min-h-screen px-4 text-slate-600'>
        {backendError || 'Loading…'}
      </div>
    )
  }

  // No account yet: the first visitor creates the only account on this machine.
  const firstRun = !status.configured

  const handleSubmit = async (e: SubmitEvent<HTMLFormElement>) => {
    e.preventDefault()
    if (!username || !password) {
      setError('Please enter a username and password.')
      return
    }
    if (firstRun && password !== confirm) {
      setError('The passwords do not match.')
      return
    }
    setBusy(true)
    setError('')
    try {
      const next = firstRun ? await createAccount(username, password) : await signIn(username, password)
      setPassword('')
      setConfirm('')
      setStatus(next)
      navigate('/home', { replace: true })
    } catch (err) {
      setPassword('')
      setConfirm('')
      setError(err instanceof Error ? err.message : 'Sign-in failed.')
      // Someone else may have created the account meanwhile; show the right form.
      if (firstRun) setStatus({ ...status, configured: true })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className='flex items-center justify-center min-h-screen px-4'>
      <form
        onSubmit={handleSubmit}
        className='w-full max-w-sm p-8 shadow bg-gray-300 shadow-lg rounded-xl flex flex-col gap-4'
      >
        <h1 className='text-2xl font-bold text-center'>{firstRun ? 'Create your account' : 'Login'}</h1>
        {firstRun && (
          <p className='text-sm text-slate-700'>
            This is the first sign-in on this computer. Choose a username and a password of at least
            12 characters. They are stored only on this machine, as a salted hash.
          </p>
        )}

        <label className='flex flex-col gap-1'>
          <span className='text-sm font-medium'>Username</span>
          <input
            type='text'
            autoComplete='username'
            maxLength={32}
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            className={inputClass}
          />
        </label>

        <label className='flex flex-col gap-1'>
          <span className='text-sm font-medium'>Password</span>
          <input
            type='password'
            autoComplete={firstRun ? 'new-password' : 'current-password'}
            minLength={firstRun ? 12 : undefined}
            maxLength={128}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className={inputClass}
          />
        </label>

        {firstRun && (
          <label className='flex flex-col gap-1'>
            <span className='text-sm font-medium'>Confirm password</span>
            <input
              type='password'
              autoComplete='new-password'
              maxLength={128}
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              className={inputClass}
            />
          </label>
        )}

        {error && <p className='text-sm text-red-600' role='alert'>{error}</p>}

        <button
          type='submit'
          disabled={busy}
          className='py-2 rounded-md bg-slate-500 text-white font-semibold hover:bg-slate-600 hover:cursor-pointer disabled:opacity-60'
        >
          {busy ? 'Please wait…' : firstRun ? 'Create account' : 'Sign in'}
        </button>
      </form>
    </div>
  )
}
