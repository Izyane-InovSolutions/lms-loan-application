import React, { useCallback, useEffect, useState } from 'react'
import { ArrowLeft, FileText, Loader2 } from 'lucide-react'

import { formatKwacha } from '@/domain/loanProducts'
import { perPeriod } from '@/domain/loanTerms'
import { LOAN_TYPE_LABELS } from '@/domain/applications'
import { api } from '@/shared/api/client'
import { dateLabel } from './dateLabel'
import { Progress, StatusPill } from './ApplicationList'
import { OfferDocuments, OfferPanel } from './OfferPanel'
import { StageDocuments } from './StageDocuments'
import { RespondToRequest, WithdrawLink } from './Requests'

export function ApplicationDetail({ id, email, onBack }) {
  const [state, setState] = useState({ status: 'loading' })

  const load = useCallback(async () => {
    try {
      const data = await api(`/me/applications/${id}`)
      setState({ status: 'ready', ...data })
    } catch (error) {
      setState({ status: 'error', message: error.message })
    }
  }, [id])

  useEffect(() => {
    load()
  }, [load])

  return (
    <div className="mx-auto max-w-3xl">
      <button type="button" onClick={onBack} className="inline-flex items-center gap-1.5 text-sm font-medium text-primary underline-offset-4 hover:underline">
        <ArrowLeft className="size-4" aria-hidden="true" />
        All applications
      </button>
      {state.status === 'loading' ? (
        <Loader2 className="mt-10 size-6 animate-spin text-muted-foreground" aria-label="Loading" />
      ) : state.status === 'error' ? (
        <p role="alert" className="mt-8 text-destructive">{state.message}</p>
      ) : (
        <>
          <div className="mt-4 flex flex-wrap items-start justify-between gap-3">
            <div>
              <h1 className="text-3xl font-semibold tracking-tight">
                {formatKwacha(state.application.amount)} {(state.application.productName || LOAN_TYPE_LABELS[state.application.loanType]).toLowerCase()}
              </h1>
              <p className="mt-1 text-muted-foreground">
                {state.application.reference}, {state.application.tenure} months, about {formatKwacha(Math.round(state.application.monthlyInstalment))} {perPeriod(state.application.repaymentFrequency)}
              </p>
            </div>
            <StatusPill application={state.application} />
          </div>
          <Progress status={state.application.status} />

          {state.application.offer ? <OfferPanel application={state.application} documents={state.offerDocuments || []} email={email} onDone={load} /> : null}
          {!state.application.offer && state.offerDocuments?.length ? <OfferDocuments documents={state.offerDocuments} applicationId={state.application.id} title="Your loan documents" /> : null}
          {state.stageDocuments?.length ? <StageDocuments application={state.application} documents={state.stageDocuments} email={email} onDone={load} /> : null}
          {state.application.infoRequest ? <RespondToRequest application={state.application} onDone={load} /> : null}

          <section className="mt-10">
            <h2 className="text-base font-semibold">What’s happened</h2>
            <ol className="relative mt-4 space-y-5 before:absolute before:inset-y-2 before:left-[5px] before:w-px before:bg-border">
              {state.events.map((event) => (
                <li key={event.id} className="relative pl-6">
                  <span className="absolute left-0 top-1.5 size-[11px] rounded-full border-2 border-background bg-primary/70" aria-hidden="true" />
                  <p className="text-sm">{event.message}</p>
                  <p className="text-xs text-muted-foreground">{dateLabel(event.at)}</p>
                </li>
              ))}
            </ol>
          </section>

          {state.application.canWithdraw && !state.application.offer ? <WithdrawLink application={state.application} onDone={load} /> : null}

          <section className="mt-10">
            <h2 className="text-base font-semibold">Documents you sent</h2>
            <ul className="mt-3 divide-y rounded-xl border">
              {state.documents.map((document) => (
                <li key={document.id} className="flex items-center gap-3 px-4 py-3 text-sm">
                  <FileText className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  <span className="min-w-0 flex-1 truncate">{document.label}</span>
                  <a
                    href={`/api/v1/applications/${state.application.id}/documents/${document.id}`}
                    target="_blank"
                    rel="noreferrer"
                    className="shrink-0 font-medium text-primary underline-offset-4 hover:underline"
                  >
                    View
                  </a>
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
    </div>
  )
}

/** The button text for opening a document: "View offer letter", "View key facts statement"… */
export function viewLabel(document) {
  if (document.kind === 'offer_letter') return 'View offer letter'
  return document.label ? `View ${document.label.toLowerCase()}` : 'View document'
}

