import React from 'react'
import { ArrowLeft, FileText, Loader2 } from 'lucide-react'

import { formatKwacha } from '@/domain/loanProducts'
import { perPeriod } from '@/domain/loanTerms'
import { LOAN_TYPE_LABELS } from '@/domain/applications'
import { useMyApplication } from '../api'
import { dateLabel } from './dateLabel'
import { Progress, StatusPill } from './ApplicationList'
import { OfferDocuments, OfferPanel } from './OfferPanel'
import { StageDocuments } from './StageDocuments'
import { RespondToRequest, WithdrawLink } from './Requests'
import { MyObligations } from '../components/MyObligations'

export function ApplicationDetail({ id, onBack }) {
  const { data, isError, error } = useMyApplication(id)

  return (
    <div className="mx-auto max-w-3xl">
      <button type="button" onClick={onBack} className="inline-flex items-center gap-1.5 text-sm font-medium text-primary underline-offset-4 hover:underline">
        <ArrowLeft className="size-4" aria-hidden="true" />
        All applications
      </button>
      {!data ? (
        isError ? (
          <p role="alert" className="mt-8 text-destructive">{error.message}</p>
        ) : (
          <Loader2 className="mt-10 size-6 animate-spin text-muted-foreground" aria-label="Loading" />
        )
      ) : (
        <>
          <div className="mt-4 flex flex-wrap items-start justify-between gap-3">
            <div>
              <h1 className="text-3xl font-semibold tracking-tight">
                {formatKwacha(data.application.amount)} {(data.application.productName || LOAN_TYPE_LABELS[data.application.loanType]).toLowerCase()}
              </h1>
              <p className="mt-1 text-muted-foreground">
                {data.application.reference}, {data.application.tenure} months, about {formatKwacha(Math.round(data.application.monthlyInstalment))} {perPeriod(data.application.repaymentFrequency)}
              </p>
            </div>
            <StatusPill application={data.application} />
          </div>
          <Progress status={data.application.status} />

          {data.application.offer ? <OfferPanel application={data.application} documents={data.offerDocuments || []}  /> : null}
          {!data.application.offer && data.offerDocuments?.length ? <OfferDocuments documents={data.offerDocuments} applicationId={data.application.id} title="Your loan documents" /> : null}
          {data.stageDocuments?.length ? <StageDocuments application={data.application} documents={data.stageDocuments}  /> : null}
          {data.application.infoRequest ? <RespondToRequest application={data.application} /> : null}
          <MyObligations application={data.application} events={data.events.length} />

          <section className="mt-10">
            <h2 className="text-base font-semibold">What’s happened</h2>
            <ol className="relative mt-4 space-y-5 before:absolute before:inset-y-2 before:left-[5px] before:w-px before:bg-border">
              {data.events.map((event) => (
                <li key={event.id} className="relative pl-6">
                  <span className="absolute left-0 top-1.5 size-[11px] rounded-full border-2 border-background bg-primary/70" aria-hidden="true" />
                  <p className="text-sm">{event.message}</p>
                  <p className="text-xs text-muted-foreground">{dateLabel(event.at)}</p>
                </li>
              ))}
            </ol>
          </section>

          {data.application.canWithdraw && !data.application.offer ? <WithdrawLink application={data.application} /> : null}

          <section className="mt-10">
            <h2 className="text-base font-semibold">Documents you sent</h2>
            <ul className="mt-3 divide-y rounded-xl border">
              {data.documents.map((document) => (
                <li key={document.id} className="flex items-center gap-3 px-4 py-3 text-sm">
                  <FileText className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  <span className="min-w-0 flex-1 truncate">{document.label}</span>
                  <a
                    href={`/api/v1/applications/${data.application.id}/documents/${document.id}`}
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

