import React from 'react'
import { Link, useLocation } from 'react-router-dom'
import { Loader2 } from 'lucide-react'

import { Logo } from '@/shared/brand/Logo'
import { useBranding } from '@/shared/brand/BrandingProvider'
import { SiteFooter } from '@/shared/ui/site/SiteFooter'
import { Button } from '@/shared/ui/button'
import { useSession, useSignOut } from '../api'
import { SignIn } from './SignIn'
import { Applications } from './ApplicationList'

/**
 * The applicant's own page: sign in with an emailed code, see each application's
 * progress in plain words, and answer when a loan officer asks for something.
 */
export default function MyApplicationsPage() {
  const location = useLocation()
  const { name: brand } = useBranding()
  const session = useSession()
  const signOut = useSignOut()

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
        {!session.data ? (
          <Loader2 className="mx-auto size-6 animate-spin text-muted-foreground" aria-label="Loading" />
        ) : session.data.user?.role === 'customer' ? (
          <Applications user={session.data.user} onSignOut={() => signOut.mutate()} />
        ) : (
          <SignIn initialEmail={location.state?.email || ''} staffUser={session.data.user} />
        )}
      </main>
      <SiteFooter />
    </div>
  )
}

