import React, { useCallback, useEffect, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { Loader2 } from 'lucide-react'

import { Logo } from '@/shared/brand/Logo'
import { useBranding } from '@/shared/brand/BrandingProvider'
import { SiteFooter } from '@/shared/ui/site/SiteFooter'
import { Button } from '@/shared/ui/button'
import { api } from '@/shared/api/client'
import { SignIn } from './SignIn'
import { Applications } from './ApplicationList'

/**
 * The applicant's own page: sign in with an emailed code, see each application's
 * progress in plain words, and answer when a loan officer asks for something.
 */
export default function MyApplicationsPage() {
  const location = useLocation()
  const { name: brand } = useBranding()
  const [session, setSession] = useState({ status: 'loading', user: null })

  const refreshSession = useCallback(async () => {
    const { user } = await api('/auth/me').catch(() => ({ user: null }))
    setSession({ status: user?.role === 'customer' ? 'signed-in' : 'signed-out', user })
  }, [])

  useEffect(() => {
    refreshSession()
  }, [refreshSession])

  const signOut = async () => {
    await api('/auth/logout', { method: 'POST' }).catch(() => {})
    setSession({ status: 'signed-out', user: null })
  }

  return (
    <div className="flex min-h-screen flex-col bg-background">
      <header className="border-b">
        <div className="container flex h-16 items-center justify-between">
          <Link to="/" className="flex items-center gap-2.5 font-semibold">
            <Logo size="sm" showWordmark={false} />
            {brand}
          </Link>
          <Button asChild variant="ghost" size="sm">
            <Link to="/">Home</Link>
          </Button>
        </div>
      </header>
      <main className="container flex-1 py-10 sm:py-14">
        {session.status === 'loading' ? (
          <Loader2 className="mx-auto size-6 animate-spin text-muted-foreground" aria-label="Loading" />
        ) : session.status === 'signed-in' ? (
          <Applications user={session.user} onSignOut={signOut} />
        ) : (
          <SignIn initialEmail={location.state?.email || ''} onSignedIn={refreshSession} staffUser={session.user} />
        )}
      </main>
      <SiteFooter />
    </div>
  )
}

