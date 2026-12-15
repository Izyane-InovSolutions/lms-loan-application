import React, { useEffect, useRef, useState } from 'react'
import { ChevronDown, ClipboardList, FileText, Gauge, MapPin, Sparkles, UserCheck } from 'lucide-react'
import { cn } from '@/shared/lib/utils'
import { timeAgo } from '@/shared/ui/workspace'

const RECOMMENDATIONS = {
  proceed: { label: 'Proceed', tone: 'text-success' },
  review: { label: 'Look closely', tone: 'text-warning' },
  decline_likely: { label: 'Decline likely', tone: 'text-destructive' },
}

const EVIDENCE_ICONS = {
  form: ClipboardList,
  location: MapPin,
  crb: Gauge,
  entered: UserCheck,
}

export function Evidence({ items, onOpenDocument, onOpenDetails, className = 'mt-1.5' }) {
  if (!items.length) return null
  return (
    <div className={cn('flex flex-wrap items-center gap-1.5', className)}>
      <span className="text-[11px] text-muted-foreground">Based on</span>
      {items.map((item) => {
        const chip = 'inline-flex max-w-full items-center gap-1 rounded-full border bg-background px-2 py-0.5 text-[11px] font-medium text-foreground'
        if (item.kind === 'document') {
          return (
            <button
              key={item.document.id}
              type="button"
              onClick={() => onOpenDocument(item.document.id)}
              title={`Open ${item.document.filename}`}
              className={cn(chip, 'transition-colors hover:border-primary hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring')}
            >
              <FileText className="size-3 shrink-0" aria-hidden="true" />
              <span className="truncate">{item.document.label}</span>
            </button>
          )
        }
        if (item.kind === 'missing') {
          return (
            <span key={item.label} className={cn(chip, 'text-muted-foreground')}>
              <FileText className="size-3 shrink-0" aria-hidden="true" />
              <span className="truncate">{item.label}</span>
            </span>
          )
        }
        const Icon = EVIDENCE_ICONS[item.kind]
        const content = (
          <>
            <Icon className="size-3 shrink-0" aria-hidden="true" />
            <span className="truncate">{item.label}</span>
          </>
        )
        return item.kind === 'form' ? (
          <button
            key={item.label}
            type="button"
            onClick={onOpenDetails}
            className={cn(chip, 'transition-colors hover:border-primary hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring')}
          >
            {content}
          </button>
        ) : (
          <span key={item.label} className={chip}>
            {content}
          </span>
        )
      })}
    </div>
  )
}

// The AI's overall score, in bands (api/_lib/ai/prescreen.js asks for the same ones).
const SCORE_BANDS = [
  { min: 80, label: 'Strong', tone: 'text-success' },
  { min: 60, label: 'Fair', tone: 'text-primary' },
  { min: 40, label: 'Weak', tone: 'text-warning' },
  { min: 0, label: 'Poor', tone: 'text-destructive' },
]

export const scoreBand = (score) => SCORE_BANDS.find((band) => score >= band.min)

/**
 * A card's frame: a button that opens its details below when `onSelect` is given (the
 * open one ringed, with a chevron), else a plain box.
 */
function CardFrame({ active, onSelect, label, className, children }) {
  const row = <span className={cn('flex w-full min-w-0 items-center gap-3', className)}>{children}</span>
  const frame = 'flex w-full flex-col rounded-xl border bg-card text-left shadow-sm'
  if (!onSelect) return <div className={cn(frame, 'px-4 py-3.5')}>{row}</div>
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-expanded={Boolean(active)}
      aria-label={`${label}: ${active ? 'hide' : 'show'} details`}
      className={cn(
        frame,
        // A card you can open: it lifts and takes the brand colour on hover, and stays ringed while open.
        'group overflow-hidden transition-all hover:-translate-y-0.5 hover:border-primary/50 hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
        active && 'border-primary shadow-md ring-1 ring-primary'
      )}
    >
      <span className="flex w-full flex-1 items-center px-4 py-3.5">{row}</span>
      <span
        className={cn(
          'flex w-full items-center justify-between border-t px-4 py-1.5 text-xs font-extrabold transition-colors',
          active ? 'border-primary/30 bg-primary text-primary-foreground' : 'bg-primary/[0.04] text-primary group-hover:bg-primary/10'
        )}
      >
        {active ? 'Hide details' : 'View details'}
        <ChevronDown className={cn('size-3.5 transition-transform', active && 'rotate-180')} aria-hidden="true" />
      </span>
    </button>
  )
}

/** The AI's score out of 100 as a ring, with its band and the recommendation beside it. */
export function ScoreCard({ review, active, onSelect }) {
  const recommendation = RECOMMENDATIONS[review.recommendation]
  const scored = Number.isFinite(review.score)
  const band = scored ? scoreBand(review.score) : null
  const circumference = 2 * Math.PI * 34
  return (
    <CardFrame active={active} onSelect={onSelect} label="AI score" className="gap-4">
      <div className={cn('relative size-20 shrink-0', band?.tone || 'text-muted-foreground')}>
        <svg viewBox="0 0 80 80" className="size-full -rotate-90" aria-hidden="true">
          <circle cx="40" cy="40" r="34" fill="none" strokeWidth="7" className="stroke-muted" />
          {scored ? (
            <circle cx="40" cy="40" r="34" fill="none" strokeWidth="7" stroke="currentColor" strokeLinecap="round" strokeDasharray={`${(review.score / 100) * circumference} ${circumference}`} />
          ) : null}
        </svg>
        <span className="absolute inset-0 flex flex-col items-center justify-center">
          <span className="text-xl font-extrabold leading-none text-foreground">{scored ? review.score : '–'}</span>
          <span className="text-[10px] font-extrabold text-muted-foreground">/ 100</span>
        </span>
      </div>
      <div className="min-w-0 font-extrabold">
        <p className="text-xs font-bold text-muted-foreground">AI score</p>
        <p className={cn('text-sm font-extrabold', band?.tone || 'text-muted-foreground')}>{band ? band.label : 'Not scored yet'}</p>
        <p className={cn('mt-1 flex flex-wrap items-center gap-x-1.5 text-xs font-extrabold', recommendation?.tone || 'text-foreground')}>
          <Sparkles className="size-3" aria-hidden="true" />
          {recommendation?.label || 'No recommendation'}
          {review.riskLevel ? <span className="whitespace-nowrap font-extrabold text-muted-foreground">· {review.riskLevel[0].toUpperCase() + review.riskLevel.slice(1)} risk</span> : null}
        </p>
      </div>
    </CardFrame>
  )
}

/** The AI's summary, two lines until opened. */
export function AiSummary({ text }) {
  const [open, setOpen] = useState(false)
  const [clipped, setClipped] = useState(false)
  const ref = useRef(null)
  // "Read more" only when two lines don't hold it, at this width.
  useEffect(() => {
    const node = ref.current
    if (!node || open) return undefined
    const measure = () => setClipped(node.scrollHeight > node.clientHeight + 1)
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(node)
    return () => observer.disconnect()
  }, [text, open])
  return (
    <div className="text-sm leading-relaxed text-foreground">
      <p ref={ref} className={cn(!open && 'line-clamp-2')}>{text}</p>
      {clipped || open ? (
        <button type="button" onClick={() => setOpen(!open)} className="mt-1 text-xs font-medium text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
          {open ? 'Show less' : 'Read more'}
        </button>
      ) : null}
    </div>
  )
}

/** A card's figure with a small picture of it on the left (`graphic`). */
export function Tile({ label, graphic, active, onSelect, children }) {
  return (
    <CardFrame active={active} onSelect={onSelect} label={label}>
      {graphic ? <div className="shrink-0">{graphic}</div> : null}
      <div className="min-w-0">
        <p className="text-xs font-bold text-muted-foreground">{label}</p>
        <div className="mt-1 font-extrabold">{children}</div>
      </div>
    </CardFrame>
  )
}

/**
 * A whole split into parts, as a ring like the AI score's: `parts` is [{ value, tone }]
 * (a text colour class), drawn clockwise from the top with a small gap between them.
 * `label` names the split for screen readers; `children` sits in the hole.
 */
export function Ring({ parts, label, children, size = 52 }) {
  const radius = 21
  const circumference = 2 * Math.PI * radius
  const total = parts.reduce((sum, part) => sum + part.value, 0)
  const shown = parts.filter((part) => part.value > 0)
  const gap = shown.length > 1 ? 3 : 0
  let offset = 0
  return (
    <div className="relative" style={{ width: size, height: size }} role="img" aria-label={label}>
      <svg viewBox="0 0 52 52" className="size-full -rotate-90" aria-hidden="true">
        <circle cx="26" cy="26" r={radius} fill="none" strokeWidth="6" className="stroke-muted" />
        {total
          ? shown.map((part, index) => {
              const length = (part.value / total) * circumference
              const segment = (
                <circle
                  key={index}
                  cx="26"
                  cy="26"
                  r={radius}
                  fill="none"
                  strokeWidth="6"
                  stroke="currentColor"
                  className={part.tone}
                  strokeDasharray={`${Math.max(length - gap, 1)} ${circumference}`}
                  strokeDashoffset={-offset}
                />
              )
              offset += length
              return segment
            })
          : null}
      </svg>
      {children ? <span className="absolute inset-0 grid place-items-center text-xs font-semibold tabular-nums text-foreground">{children}</span> : null}
    </div>
  )
}

// The bureau's score range, for the gauge.
const CRB_MIN = 300

const CRB_MAX = 850

/** The CRB score on a half-dial from high risk (left) to very low risk (right), coloured by its band. */
function CrbGauge({ score, tone }) {
  const radius = 21
  const half = Math.PI * radius
  const share = score == null ? 0 : Math.min(1, Math.max(0, (score - CRB_MIN) / (CRB_MAX - CRB_MIN)))
  // The needle's tip, on the arc.
  const angle = Math.PI * (1 - share)
  const tipX = 26 + radius * Math.cos(angle)
  const tipY = 30 - radius * Math.sin(angle)
  return (
    <svg viewBox="0 0 52 36" width="52" height="36" role="img" aria-label={score == null ? 'No score' : `Score ${score} on a range of ${CRB_MIN} to ${CRB_MAX}`}>
      <path d={`M5 30 A${radius} ${radius} 0 0 1 47 30`} fill="none" strokeWidth="6" strokeLinecap="round" className="stroke-muted" />
      {score != null ? (
        <>
          <path
            d={`M5 30 A${radius} ${radius} 0 0 1 47 30`}
            fill="none"
            strokeWidth="6"
            strokeLinecap="round"
            stroke="currentColor"
            className={tone || 'text-foreground'}
            strokeDasharray={`${share * half} ${half}`}
          />
          <circle cx={tipX} cy={tipY} r="4" fill="hsl(var(--card))" stroke="currentColor" strokeWidth="2" className={tone || 'text-foreground'} />
        </>
      ) : null}
    </svg>
  )
}

// The bureau's risk band, as the tone of the score: lower risk reads as good.
const BAND_TONE = { 'Very low risk': 'text-success', 'Low risk': 'text-success', 'Medium risk': 'text-warning', 'High risk': 'text-destructive' }

/** The credit bureau tile: the score and its band, and when the report was pulled (the Credit bureau panel has the report). */
export function CrbTile({ reports = [], applies = true, hasConsent, score, active, onSelect }) {
  const latest = reports[0]
  const band = latest?.report?.band
  const note = latest
    ? `${latest.report?.sample ? 'Sample · ' : ''}${timeAgo(latest.createdAt)}`
    : score != null
      ? 'No report on file'
      : !applies
        ? 'Passport holder'
        : hasConsent
          ? 'Not pulled yet'
          : 'No consent'
  return (
    <Tile label="CRB score" graphic={<CrbGauge score={score} tone={BAND_TONE[band]} />} active={active} onSelect={onSelect}>
      <p className={cn('text-sm font-extrabold', score == null ? 'text-muted-foreground' : BAND_TONE[band] || 'text-foreground')}>
        {score == null ? 'No score' : <span className="tabular-nums">{score}</span>}
        {score != null && band ? <span className="font-extrabold">{` · ${band}`}</span> : null}
      </p>
      <p className="mt-1 text-xs font-extrabold text-muted-foreground">{note}</p>
    </Tile>
  )
}
