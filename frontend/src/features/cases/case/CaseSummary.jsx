import React, { useEffect, useRef, useState } from 'react'
import { AlertTriangle, Check, CheckCircle2, CircleDashed, ClipboardList, FileText, Loader2, RefreshCw, ShieldAlert, Sparkles } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { cn } from '@/shared/lib/utils'
import { FACTS, OUTCOMES, describeCondition, formatFact } from '@/domain/creditRules'
import { OutcomeMark, timeAgo } from '@/shared/ui/workspace'
import { documentProblems, CHECKABLE, DOCUMENT_TESTS, FROM_DOCUMENT, evidenceForFact } from './summary/evidence'
import { Evidence, ScoreCard, AiSummary, Tile, Ring, CrbTile } from './summary/cards'
import { UncheckedRules } from './summary/UncheckedRules'

/*
 * Everything the automatic assessment found, before the officer reads the form or the
 * files: the policy rules' result, the AI's review, and each document's check — every
 * point with the evidence it rests on, so it can be opened and checked against the original.
 */

export { documentProblems, expectedForSlot } from './summary/evidence'
export { scoreBand } from './summary/cards'

const OUTCOME_ORDER = { decline: 0, refer: 1, warn: 2 }

const SEVERITY_ORDER = { high: 0, medium: 1, low: 2 }

const CATEGORIES = {
  affordability: 'Affordability',
  documents: 'Documents',
  consistency: 'Consistency',
  completeness: 'Completeness',
  authenticity: 'Authenticity',
  other: 'Other',
}

function SubHeading({ icon: Icon, children, aside }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <h3 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        <Icon className="size-3.5" aria-hidden="true" />
        {children}
      </h3>
      {aside ? <span className="text-xs text-muted-foreground">{aside}</span> : null}
    </div>
  )
}

/** The rules' detail line: the actual figure beside the threshold, and where it came from. */
const ruleDetail = (result) =>
  result.operator === 'missing'
    ? result.reason || `${FACTS[result.fact]?.label} isn’t known.`
    : `${FACTS[result.fact]?.label}: ${formatFact(result.fact, result.actual)} (rule: ${describeCondition(result).replace(`${FACTS[result.fact]?.label} `, '')})${result.source ? `. ${result.source}.` : ''}`

/**
 * @param showAi  whether this person sees the AI review (credit staff)
 * @param onOpenDocument  opens one document in the Documents tab
 * @param onOpenDetails   opens the application form (Details tab)
 * @param actions  what an unchecked rule's button does, by the action its reason names
 *                 (enter_figure, ask_applicant, run_crb, rerun, settings); missing: no button
 */
export function CaseSummary({ application, documents: allDocuments, prescreen, zra, crb, crbDetail = null, showAi, canRerun, onRerun, onOpenDocument, onOpenDetails, actions: given = {} }) {
  const [busy, setBusy] = useState(false)
  // Which card's details are open below the cards ('ai', 'rules', 'documents', 'crb'), or null: only the cards show until one is picked.
  const [report, setReport] = useState(null)
  const toggle = (key) => setReport((open) => (open === key ? null : key))
  // "Go to credit check" on a rule it couldn't check opens the bureau card here.
  const actions = { ...given, ...(given.run_crb && crbDetail ? { run_crb: () => openReport('crb') } : {}) }
  const reportRef = useRef(null)
  const [scrollToReport, setScrollToReport] = useState(false)
  const openReport = (tab) => {
    setReport(tab)
    setScrollToReport(true)
  }
  useEffect(() => {
    if (scrollToReport && report) {
      reportRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
      setScrollToReport(false)
    }
  }, [scrollToReport, report])
  // Only the copies in force: a document sent again after a request replaces the earlier one here, as in the rules.
  const documents = allDocuments.filter((document) => !document.supersededBy)
  const replacesEarlier = (document) => allDocuments.some((entry) => entry.supersededBy === document.id)
  const rerun = async () => {
    setBusy(true)
    try {
      await onRerun()
    } finally {
      setBusy(false)
    }
  }

  if (!prescreen) {
    return (
      <section className="rounded-xl border bg-card p-5">
        <h2 className="text-sm font-semibold text-foreground">Assessment summary</h2>
        <p className="mt-2 flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="size-4 animate-spin" aria-hidden="true" />
          Running the policy rules and the AI review…
        </p>
      </section>
    )
  }

  const context = {
    application,
    documents,
    sources: prescreen.facts?._notes?.sources || {},
  }
  const evidence = (result) => evidenceForFact(result.fact, { ...context, source: result.source })
  const fired = prescreen.ruleResults.filter((result) => result.state === 'fired').sort((a, b) => OUTCOME_ORDER[a.outcome] - OUTCOME_ORDER[b.outcome])
  const unknown = prescreen.ruleResults.filter((result) => result.state === 'not_evaluated')
  const passed = prescreen.ruleResults.filter((result) => result.state === 'passed')

  const review = showAi ? prescreen.aiReview : null
  // A flag that only restates a rule that fired adds nothing beside it.
  const ruleMessages = new Set(fired.map((result) => result.message.trim().toLowerCase()))
  const flags = [...(review?.flags || [])].filter((flag) => !ruleMessages.has(String(flag.detail).trim().toLowerCase())).sort((a, b) => SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity])
  // A flag's refs (D1, D2…) are the documents the review was given, in its documentFindings.
  const flagEvidence = (flag) =>
    [...new Set(flag.documents || [])].flatMap((ref) => {
      const finding = review.documentFindings?.find((entry) => entry.ref === ref)
      const document = finding?.documentId && documents.find((entry) => entry.id === finding.documentId)
      if (document) return [{ kind: 'document', document }]
      return finding ? [{ kind: 'missing', label: finding.slot || finding.docType }] : []
    })

  const checked = documents.map((document) => ({
    document,
    ...documentProblems(application, document),
  }))
  const withFindings = checked.filter((entry) => entry.problems.length || entry.tampering.length)
  const unchecked = documents.filter(DOCUMENT_TESTS.documents_unchecked)
  // Each document figure the rules used, under the document it was read from.
  const figuresFrom = (document) =>
    Object.entries(FROM_DOCUMENT)
      .filter(([fact, docType]) => docType === document.docType && prescreen.facts?.[fact] != null && !context.sources[fact]?.startsWith('Entered by'))
      .map(([fact]) => `${FACTS[fact].label}: ${formatFact(fact, prescreen.facts[fact])}`)

  // The credit bureau's score: the latest report's, else the one the rules ran on. No tile where no bureau is set up and nothing was pulled.
  const showCrb = Boolean(crb && (crb.provider || crb.reports?.length))
  const crbScore = crb?.reports?.[0]?.score ?? prescreen.facts?.crb_score ?? null

  return (
    <section aria-labelledby="case-summary-title">
      <div className="flex items-start justify-between gap-3 pb-3">
        <div className="min-w-0">
          <h2 id="case-summary-title" className="text-sm font-semibold text-foreground">
            Assessment summary
          </h2>
          <p className="mt-0.5 text-xs text-muted-foreground" title={review ? 'The AI review is advisory: the rules and your judgement decide.' : undefined}>
            Rules v{prescreen.rulesetVersion} · run {timeAgo(prescreen.updatedAt)}
            {review ? ` · AI is advisory${review.sample ? ' (sample data)' : ''}` : ''}
          </p>
        </div>
        {canRerun ? (
          <Button variant="ghost" size="sm" className="shrink-0" onClick={rerun} disabled={busy} title="Run the current rules and the AI review again">
            <RefreshCw className={cn(busy && 'animate-spin')} />
            <span className="sr-only sm:not-sr-only">Run again</span>
          </Button>
        ) : null}
      </div>

      <div className="space-y-4">
        <div className={cn('grid gap-3', review && 'lg:grid-cols-[minmax(0,4fr)_minmax(0,8fr)]')}>
          {review ? <ScoreCard review={review} active={report === 'ai'} onSelect={() => toggle('ai')} /> : null}
          <div className={cn('grid gap-3', showCrb ? 'sm:grid-cols-3' : 'sm:grid-cols-2')}>
            <Tile
              label="Policy rules"
              active={report === 'rules'}
              onSelect={() => toggle('rules')}
              graphic={
                <Ring
                  label={`${fired.length} concerns, ${passed.length} passed, ${unknown.length} unchecked`}
                  parts={[
                    { value: fired.length, tone: prescreen.outcome === 'decline' ? 'text-destructive' : 'text-warning' },
                    { value: passed.length, tone: 'text-success' },
                    { value: unknown.length, tone: 'text-muted-foreground/40' },
                  ]}
                >
                  <ClipboardList className="size-4 text-muted-foreground" aria-hidden="true" />
                </Ring>
              }
            >
              <OutcomeMark outcome={prescreen.outcome} className="text-sm !font-extrabold" />
              <p className="mt-1 text-xs font-extrabold text-muted-foreground">
                {fired.length} {fired.length === 1 ? 'concern' : 'concerns'} · {passed.length} passed
                {unknown.length ? ` · ${unknown.length} unchecked` : ''}
              </p>
            </Tile>
            <Tile
              label="Documents"
              active={report === 'documents'}
              onSelect={() => toggle('documents')}
              graphic={
                <Ring
                  label={`${withFindings.length} of ${documents.length} with findings, ${unchecked.length} not checked`}
                  parts={[
                    { value: withFindings.length, tone: 'text-warning' },
                    { value: Math.max(0, documents.length - withFindings.length - unchecked.length), tone: 'text-success' },
                    { value: unchecked.length, tone: 'text-muted-foreground/40' },
                  ]}
                >
                  <FileText className="size-4 text-muted-foreground" aria-hidden="true" />
                </Ring>
              }
            >
              <p className={cn('text-sm font-extrabold', withFindings.length ? 'text-warning' : 'text-success')}>
                {withFindings.length ? `${withFindings.length} of ${documents.length} with findings` : documents.length ? 'No findings' : 'None uploaded'}
              </p>
              {documents.length ? (
                <p className="mt-1 text-xs font-extrabold text-muted-foreground">{unchecked.length ? `${unchecked.length} not checked` : 'All checked'}</p>
              ) : null}
            </Tile>
            {showCrb ? <CrbTile {...crb} score={crbScore} active={report === 'crb'} onSelect={crbDetail ? () => toggle('crb') : undefined} /> : null}
          </div>
        </div>
        {showAi && !review && prescreen.aiError ? <p className="text-sm text-muted-foreground">The AI review couldn’t run.</p> : null}

        {report ? (
            <div ref={reportRef} className={cn('scroll-mt-4 space-y-4', report !== 'crb' && 'rounded-xl border bg-card p-4 shadow-sm')}>
              {report === 'rules' ? (
                <div className="space-y-3">
                  <SubHeading icon={ClipboardList}>Policy rules</SubHeading>
                  {fired.length ? (
                    <ul className="space-y-3">
                      {fired.map((result) => (
                        <li key={result.id} className="flex gap-2.5 text-sm">
                          <AlertTriangle
                            className={cn('mt-0.5 size-4 shrink-0', result.outcome === 'decline' ? 'text-destructive' : result.outcome === 'refer' ? 'text-warning' : 'text-muted-foreground')}
                            aria-hidden="true"
                          />
                          <div className="min-w-0">
                            <p className="text-foreground">{result.message}</p>
                            <p className="text-xs text-muted-foreground">
                              {OUTCOMES[result.outcome].label}. {ruleDetail(result)}
                            </p>
                            <Evidence items={evidence(result)} onOpenDocument={onOpenDocument} onOpenDetails={onOpenDetails} />
                          </div>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-sm text-muted-foreground">No rule raised a concern.</p>
                  )}
                  {unknown.length ? (
                    <UncheckedRules results={unknown} evidence={evidence} actions={actions} onOpenDocument={onOpenDocument} onOpenDetails={onOpenDetails} />
                  ) : null}
                  {passed.length ? (
                    <details className="text-sm">
                      <summary className="cursor-pointer text-xs font-medium text-muted-foreground hover:text-foreground">{passed.length} passed</summary>
                      <ul className="mt-2 space-y-2.5">
                        {passed.map((result) => (
                          <li key={result.id} className="flex gap-2 text-xs">
                            <Check className="mt-px size-3.5 shrink-0 text-success" aria-hidden="true" />
                            <div className="min-w-0">
                              <p className="text-muted-foreground">
                                {FACTS[result.fact]?.label}: <span className="text-foreground">{formatFact(result.fact, result.actual)}</span>
                                {result.source ? `. ${result.source}.` : ''}
                              </p>
                              <Evidence items={evidence(result)} onOpenDocument={onOpenDocument} onOpenDetails={onOpenDetails} />
                            </div>
                          </li>
                        ))}
                      </ul>
                    </details>
                  ) : null}
                </div>
              ) : null}
              {report === 'ai' && review ? (
                <div className="space-y-3">
                  <SubHeading icon={Sparkles} aside={review.model ? `${review.model}, ${timeAgo(review.generatedAt || prescreen.updatedAt)}` : null}>
                    AI review
                  </SubHeading>
                  {review.summary ? <AiSummary text={review.summary} /> : null}
                  {flags.length ? (
                    <ul className="space-y-3">
                      {flags.map((flag, index) => (
                        <li key={`${flag.category}-${index}`} className="flex gap-2.5 text-sm">
                          <AlertTriangle
                            className={cn('mt-0.5 size-4 shrink-0', flag.severity === 'high' ? 'text-destructive' : flag.severity === 'medium' ? 'text-warning' : 'text-muted-foreground')}
                            aria-hidden="true"
                          />
                          <div className="min-w-0">
                            <p className="text-foreground">{flag.detail}</p>
                            <p className="text-xs capitalize text-muted-foreground">
                              {CATEGORIES[flag.category] || flag.category}, {flag.severity} severity
                            </p>
                            <Evidence items={flagEvidence(flag)} onOpenDocument={onOpenDocument} onOpenDetails={onOpenDetails} />
                          </div>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-sm text-muted-foreground">The AI raised no flags.</p>
                  )}
                  {review.missingInformation?.length ? (
                    <div className="rounded-md border border-warning/30 bg-warning/5 p-3">
                      <p className="text-xs font-medium text-foreground">Missing information</p>
                      <ul className="mt-1 list-disc space-y-0.5 pl-5 text-xs text-muted-foreground">
                        {review.missingInformation.map((item) => (
                          <li key={item}>{item}</li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                </div>
              ) : null}
              {report === 'documents' ? (
                <div className="space-y-3">
                  <SubHeading icon={FileText} aside="Select one to open it">
                    Document checks
                  </SubHeading>
                  {documents.length ? (
                    <ul className="divide-y rounded-lg border">
                      {checked.map(({ document, problems, tampering }) => {
                        const analysis = document.aiAnalysis
                        const figures = figuresFrom(document)
                        const Icon = !analysis ? CircleDashed : tampering.length ? ShieldAlert : problems.length ? AlertTriangle : CheckCircle2
                        const tone = !analysis ? 'text-muted-foreground' : tampering.length ? 'text-destructive' : problems.length ? 'text-warning' : 'text-success'
                        return (
                          <li key={document.id}>
                            <button
                              type="button"
                              onClick={() => onOpenDocument(document.id)}
                              className="flex w-full items-start gap-3 px-4 py-3 text-left text-sm transition-colors hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                            >
                              <Icon className={cn('mt-0.5 size-4 shrink-0', tone)} aria-hidden="true" />
                              <span className="min-w-0 flex-1">
                                <span className="flex flex-wrap items-baseline gap-x-2">
                                  <span className="font-medium text-foreground">{document.label}</span>
                                  <span className="truncate text-xs text-muted-foreground">{document.filename}</span>
                                  {replacesEarlier(document) ? (
                                    <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[11px] font-medium text-primary">New copy, {timeAgo(document.createdAt)}</span>
                                  ) : null}
                                </span>
                                <span className="block text-xs text-muted-foreground">
                                  {analysis
                                    ? `Read as ${analysis.detectedType || 'unknown'}, ${analysis.legibility === 'clear' ? 'clear' : analysis.legibility === 'partly_legible' ? 'partly legible' : 'hard to read'}${analysis.sample ? ' (sample data)' : ''}`
                                    : CHECKABLE(document)
                                      ? 'Not checked automatically: check it by hand.'
                                      : 'Photo: not checked automatically.'}
                                </span>
                                {tampering.length ? <span className="mt-1 block text-xs text-destructive">Possible tampering: {tampering.join('; ')}</span> : null}
                                {problems.length ? (
                                  <span className="mt-1 block space-y-0.5">
                                    {problems.map((problem) => (
                                      <span key={problem} className="block text-xs text-foreground">
                                        {problem}
                                      </span>
                                    ))}
                                  </span>
                                ) : analysis ? (
                                  <span className="mt-1 block text-xs text-success">Matches what was asked for and agrees with the form.</span>
                                ) : null}
                                {figures.length ? <span className="mt-1 block text-xs text-muted-foreground">Used by the rules: {figures.join('; ')}</span> : null}
                              </span>
                              <span className="shrink-0 text-xs font-medium text-primary">Open</span>
                            </button>
                          </li>
                        )
                      })}
                    </ul>
                  ) : (
                    <p className="text-sm text-muted-foreground">No documents were uploaded.</p>
                  )}
                </div>
              ) : null}
              {report === 'crb' ? crbDetail : null}
            </div>
        ) : null}

        {/* The bureau report has its own panel on this tab; the ZRA check is shown here. */}
        {zra ? (
          <p className="flex items-center gap-1.5 border-t pt-4 text-xs text-muted-foreground">
            <ShieldAlert className="size-3.5" aria-hidden="true" />
            ZRA taxpayer check:{' '}
            <span className="font-medium text-foreground">
              {{
                verified: 'verified',
                mismatch: 'record differs',
                not_found: 'not found',
                unavailable: 'didn’t run',
              }[zra.status] || zra.status}
            </span>
            {zra.at ? `, ${timeAgo(zra.at)}` : ''}
          </p>
        ) : null}
      </div>
    </section>
  )
}
