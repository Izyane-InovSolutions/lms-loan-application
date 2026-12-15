import React, { useState } from 'react'
import { Link } from 'react-router-dom'
import { Loader2, MailCheck } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Label } from '@/shared/ui/label'
import { api } from '@/shared/api/client'

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

export function SignIn({ initialEmail, onSignedIn, staffUser }) {
  const [email, setEmail] = useState(initialEmail)
  const [code, setCode] = useState('')
  const [stage, setStage] = useState('email')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const sendCode = async (event) => {
    event?.preventDefault()
    const normalized = email.trim().toLowerCase()
    if (!EMAIL_PATTERN.test(normalized)) {
      setError('Enter the email address you applied with.')
      return
    }
    setBusy(true)
    setError('')
    try {
      const response = await fetch('/api/otp/request', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: normalized, purpose: 'login' }) })
      const body = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(body.message || 'We could not send a code. Try again.')
      setStage('code')
    } catch (sendError) {
      setError(sendError.message)
    } finally {
      setBusy(false)
    }
  }

  const verify = async (event) => {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      await api('/auth/customer', { method: 'POST', body: { email: email.trim().toLowerCase(), code: code.trim() } })
      await onSignedIn()
    } catch (verifyError) {
      setError(verifyError.message)
      setBusy(false)
    }
  }

  return (
    <div className="mx-auto max-w-md">
      <h1 className="text-3xl font-semibold tracking-tight">Your applications</h1>
      <p className="mt-2 text-muted-foreground">
        {stage === 'email'
          ? 'Enter the email address you applied with. We’ll send you a code to sign in — no password needed.'
          : `We sent a six-digit code to ${email.trim()}. It expires in 10 minutes.`}
      </p>
      {staffUser ? (
        <p className="mt-4 rounded-md bg-muted p-3 text-sm text-muted-foreground">
          You’re signed in to the staff workspace. <Link to="/admin" className="font-medium text-primary underline-offset-4 hover:underline">Go to the workspace</Link>
        </p>
      ) : null}
      <form onSubmit={stage === 'email' ? sendCode : verify} className="mt-8 space-y-4" noValidate>
        {stage === 'email' ? (
          <div className="space-y-2">
            <Label htmlFor="my-email">Email address</Label>
            <Input id="my-email" type="email" autoComplete="email" autoFocus value={email} onChange={(event) => setEmail(event.target.value)} />
          </div>
        ) : (
          <div className="space-y-2">
            <Label htmlFor="my-code">Code</Label>
            <Input
              id="my-code"
              inputMode="numeric"
              autoComplete="one-time-code"
              autoFocus
              maxLength={6}
              value={code}
              onChange={(event) => setCode(event.target.value.replace(/\D/g, '').slice(0, 6))}
              className="text-center text-lg font-semibold tracking-[0.4em]"
            />
          </div>
        )}
        {error ? (
          <p role="alert" className="text-sm font-medium text-destructive">
            {error}
          </p>
        ) : null}
        <div className="flex gap-2">
          {stage === 'code' ? (
            <Button type="button" variant="outline" onClick={() => sendCode()} disabled={busy}>
              Send a new code
            </Button>
          ) : null}
          <Button type="submit" className="flex-1" disabled={busy || (stage === 'code' && code.length < 6)}>
            {busy ? <Loader2 className="animate-spin" /> : stage === 'email' ? null : <MailCheck />}
            {stage === 'email' ? 'Send me a code' : 'Sign in'}
          </Button>
        </div>
      </form>
    </div>
  )
}

