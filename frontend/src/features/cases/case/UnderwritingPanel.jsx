import React, { useState } from 'react'
import { AlertTriangle, CheckCircle2, CircleDashed, Eye, FileText } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { cn } from '@/shared/lib/utils'
import { collateralItems, itemLabel } from '@/domain/collateral'
import { lendingCover } from '@/domain/appraisal'
import { underwritingStatus } from '@/domain/underwriting'
import { Panel, money, timeAgo } from '@/shared/ui/workspace'
import { DocumentPreview, ReviewRow } from './LegalReview'
import { SectionState } from './underwriting/parts'
import { ValuationCard } from './underwriting/ValuationCard'
import { LegalCard } from './underwriting/LegalCard'

/*
 * The case's Underwriting tab (src/domain/underwriting.js), in up to three sections, each
 * saying whether it is complete or what is missing:
 *   Asset valuation      per pledged asset: details, the valuer's report (first), the figures
 *                        and a remark (cases.work).
 *   Legal verification   per pledged asset: the title documents, title information, who
 *                        verified it, the six checks with notes, a remark (legal.verify).
 *   Document verification  every required document's current copy: verified or an issue
 *                        (legal.verify or cases.work).
 * A loan without assets has only the documents.
 */

export function UnderwritingPanel({
  application,
  documents,
  product,
  collateralCatalog,
  status: given,
  requires,
  canValue,
  canLegal,
  canVerifyDocuments,
  onSaveValuation,
  onUploadReport,
  onSaveLegal,
  onUploadLegal,
  onVerifyDocument,
  onComment,
}) {
  const [viewing, setViewing] = useState(null)
  // The server's while the case is at the stage; worked out here once it has passed, with the
  // sections the workspace asks for (requires: { requireValuation, requireLegalReview }).
  const status = given || underwritingStatus(application, documents, product, collateralCatalog, requires || {})
  const items = collateralItems(application.data)
  const cover = items.length ? lendingCover(application, collateralCatalog) : null
  const byId = (id) => documents.find((document) => document.id === id) || null

  // The sections as tabs: asset valuation and legal verification for a secured loan, and the documents always.
  const documentsMissing = status.documents.filter((document) => document.status !== 'verified').map((document) => document.label)
  const sections = [
    ...(items.length
      ? [
          { key: 'valuation', label: 'Asset valuation', complete: status.valuation.every((entry) => entry?.complete), missing: status.valuation.flatMap((entry) => (entry?.complete ? [] : entry?.missing || [])) },
          { key: 'legal', label: 'Legal verification', complete: status.legal.every((entry) => entry?.complete), missing: status.legal.flatMap((entry) => (entry?.complete ? [] : entry?.missing || [])) },
        ]
      : []),
    { key: 'documents', label: 'Document verification', complete: documentsMissing.length === 0, missing: documentsMissing },
  ]
  // Opens on the first section still to do; for a legal officer (legal only), on their legal checks.
  const [section, setSection] = useState(() =>
    canLegal && !canValue && sections.some((entry) => entry.key === 'legal') ? 'legal' : (sections.find((entry) => !entry.complete) || sections[0]).key
  )
  const current = sections.some((entry) => entry.key === section) ? section : sections[0].key

  return (
    <div className="space-y-4">
      <div className={cn('flex items-start gap-3 rounded-xl border px-5 py-4', status.complete ? 'border-success/30 bg-success/5' : 'bg-card')}>
        {status.complete ? (
          <CheckCircle2 className="mt-0.5 size-5 shrink-0 text-success" aria-hidden="true" />
        ) : (
          <CircleDashed className="mt-0.5 size-5 shrink-0 text-muted-foreground" aria-hidden="true" />
        )}
        <div className="min-w-0">
          <p className="text-sm font-semibold text-foreground">{status.complete ? 'Underwriting is complete' : 'Underwriting isn’t complete yet'}</p>
          <p className="text-xs text-muted-foreground [overflow-wrap:anywhere]">
            {status.complete
              ? 'Every section is done. The case can move on to the decision.'
              : `Waiting for ${status.hold}. Approve stays greyed out until then.`}
          </p>
        </div>
      </div>

      {cover?.short ? <CoverWarning cover={cover} /> : null}

      {sections.length > 1 ? (
        <div className="flex gap-1 overflow-x-auto border-b" role="tablist" aria-label="Underwriting">
          {sections.map((entry) => (
            <button
              key={entry.key}
              type="button"
              role="tab"
              aria-selected={current === entry.key}
              onClick={() => setSection(entry.key)}
              className={cn(
                '-mb-px flex shrink-0 items-center gap-2 border-b-2 px-3 py-2 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
                current === entry.key ? 'border-primary text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground'
              )}
            >
              {entry.label}
              {entry.complete ? (
                <CheckCircle2 className="size-4 text-success" aria-label="complete" />
              ) : (
                <span className="rounded-full bg-warning/15 px-1.5 text-[11px] font-semibold tabular-nums text-warning" aria-label={`${entry.missing.length} to do`}>
                  {entry.missing.length}
                </span>
              )}
            </button>
          ))}
        </div>
      ) : null}

      {current === 'valuation' || current === 'legal' ? items.map((item, index) => (
        <div key={index} className="space-y-2">
          {items.length > 1 ? (
            <h2 className="text-sm font-semibold text-foreground">
              Collateral {index + 1}: {itemLabel(item, collateralCatalog)}
            </h2>
          ) : null}
          <div className="space-y-4">
            {current === 'valuation' ? (
            <ValuationCard
              item={item}
              index={index}
              valuation={application.valuations?.[index]}
              entry={status.valuation[index]}
              catalog={collateralCatalog}
              editable={canValue}
              report={byId(application.valuations?.[index]?.reportId)}
              onView={setViewing}
              onSave={(values) => onSaveValuation(index, values)}
              onUpload={(file) => onUploadReport(index, file)}
            />
            ) : (
            <LegalCard
              index={index}
              record={application.verifications?.legal?.[index]}
              entry={status.legal[index]}
              editable={canLegal}
              documentOf={byId}
              onView={setViewing}
              onSave={(values) => onSaveLegal(index, values)}
              onUpload={(slot, file, label) => onUploadLegal(index, slot, file, label)}
            />
            )}
          </div>
        </div>
      )) : null}

      {current === 'documents' ? (
      <Panel
        title="Document verification"
        description="The current copy of each required document. A new copy needs checking again."
        action={<SectionState complete={status.documents.every((document) => document.status === 'verified')} missing={status.documents.filter((document) => document.status !== 'verified').map((document) => document.label)} />}
        bodyClassName="p-0"
      >
        {status.documents.length ? (
          <ul className="divide-y">
            {status.documents.map((entry) => {
              const document = byId(entry.id)
              return (
                <ReviewRow
                  key={entry.id}
                  check={application.verifications?.documents?.[entry.id]}
                  comments={application.verifications?.comments?.[`document:${entry.id}`] || []}
                  canVerify={canVerifyDocuments}
                  canComment={canVerifyDocuments && Boolean(onComment)}
                  onVerify={(next, note) => onVerifyDocument(entry.id, next, note)}
                  onComment={(text) => onComment('document', entry.id, text)}
                >
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <span className="flex min-w-0 items-center gap-1.5 font-medium text-foreground">
                      <FileText className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                      <span className="[overflow-wrap:anywhere]">{entry.label}</span>
                    </span>
                    {document ? (
                      <Button type="button" variant="outline" size="sm" className="h-7 px-2 text-xs" onClick={() => setViewing(document)}>
                        <Eye />
                        View
                      </Button>
                    ) : null}
                  </div>
                  {document ? (
                    <p className="mt-0.5 text-xs text-muted-foreground [overflow-wrap:anywhere]">
                      {document.filename} · added {timeAgo(document.createdAt)}
                    </p>
                  ) : null}
                </ReviewRow>
              )
            })}
          </ul>
        ) : (
          <p className="p-5 text-sm text-muted-foreground">No required documents on this case yet.</p>
        )}
      </Panel>
      ) : null}

      <DocumentPreview applicationId={application.id} document={viewing} onClose={() => setViewing(null)} />
    </div>
  )
}

/** The approved amount against what the assets can be lent against: a warning, never a hold. */
export function CoverWarning({ cover }) {
  return (
    <p role="status" className="flex items-start gap-2 rounded-md border border-warning/40 bg-warning/10 px-3 py-2.5 text-sm text-foreground">
      <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" />
      <span>
        The approved amount ({money(cover.amount)}) is more than the assets’ lending value ({money(cover.lendingValue)}). The decision is yours.
      </span>
    </p>
  )
}
