import React from 'react'
import { AlertCircle, AlertTriangle, Camera, CheckCircle2, FileText, Loader2, RotateCw, Sparkles, Trash2, UploadCloud } from 'lucide-react'

import { Label } from '@/shared/ui/label'
import { cn } from '@/shared/lib/utils'
import { fieldId } from '@/shared/lib/fieldId'

const formatBytes = (bytes) => {
  if (!bytes) return ''
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

/** Derives the human hint from the accept string, mirroring the validators. */
const acceptHint = (accept) =>
  accept?.includes('image') ? 'PDF, JPG or PNG · up to 3 MB' : 'PDF only · up to 4 MB'

/**
 * Document upload control.
 *
 * The native input is kept in the DOM (sr-only) so the browser file dialog, form
 * semantics and programmatic focus from the error summary all still work — the
 * visible card is a label bound to it.
 *
 * `status` is the caller's existing idle | loading | success | error state. Note
 * that nothing is transmitted at this point: files are sent when the application
 * is submitted, so the success wording is "Attached", not "Uploaded".
 *
 * `cameraFirst` puts the camera button on the left as the primary action (for
 * fields like the passport photo, once a camera has been detected) while still
 * leaving file upload available as a de-emphasized fallback link.
 *
 * `analysis` is the optional AI check for the attached file:
 * { status: 'analyzing' | 'done' | 'skipped' | 'error', notes: string[], message?, onRetry? }.
 * `message` says why a check failed; `onRetry` is set when trying again could help. It is advisory —
 * shown as a warning, never as a validation error, so it cannot stop the applicant.
 *
 * `description` is an optional line under the label saying what the document should be.
 */
export function FileUploadField({
  name,
  label,
  file,
  accept = '.pdf',
  required = false,
  error,
  status = 'idle',
  onChange,
  cameraFirst = false,
  onUseCamera,
  analysis,
  description,
  className,
}) {
  const id = fieldId(name)
  const cameraId = `${id}-camera`
  const errorId = `${id}-error`
  const hintId = `${id}-hint`

  const clear = () => onChange({ target: { files: [], value: '' } })

  const isBusy = status === 'loading'
  const isAttached = Boolean(file) && !error
  const isExistingReference = file?.__source === 'lms'

  return (
    // min-w-0 lets this shrink below the filename's min-content width (grid items
    // default to min-width:auto), and grid-cols-1 gives the inner column a 0 floor.
    // Without both, `truncate` on the filename can never engage and long names
    // push the card past its column.
    <div className={cn('grid min-w-0 grid-cols-1 content-start gap-2', className)}>
      <Label htmlFor={cameraFirst ? cameraId : id} className="flex items-baseline gap-1">
        <span>{label}</span>
        {required ? (
          <span className="text-destructive" aria-hidden="true">
            *
          </span>
        ) : null}
        {required ? <span className="sr-only">(required)</span> : null}
        {!required ? <span className="text-xs font-normal text-muted-foreground">(optional)</span> : null}
      </Label>
      {description ? <p className="-mt-1 text-xs text-muted-foreground">{description}</p> : null}

      <div
        className={cn(
          'relative rounded-md border border-dashed bg-background p-3 transition-colors',
          'focus-within:ring-2 focus-within:ring-ring focus-within:ring-offset-2',
          isAttached && 'border-solid border-success/40 bg-success/5',
          error && 'border-destructive bg-destructive/5'
        )}
      >
        <input
          id={id}
          type="file"
          accept={accept}
          onChange={onChange}
          className="sr-only"
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? errorId : hintId}
        />

        <div className="flex items-center gap-3">
          {cameraFirst ? (
            <button
              type="button"
              id={cameraId}
              onClick={onUseCamera}
              disabled={isBusy}
              aria-describedby={error ? errorId : hintId}
              className={cn(
                'inline-flex shrink-0 items-center gap-1.5 rounded-md border border-input bg-background px-2.5 py-2 text-xs font-semibold transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                isAttached ? 'text-success' : 'text-primary'
              )}
            >
              {isBusy ? (
                <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Camera className="size-3.5" aria-hidden="true" />
              )}
              {isAttached ? 'Retake' : 'Camera'}
            </button>
          ) : (
            <span
              className={cn(
                'grid size-9 shrink-0 place-items-center rounded-md',
                isAttached ? 'bg-success/10 text-success' : error ? 'bg-destructive/10 text-destructive' : 'bg-secondary text-muted-foreground'
              )}
            >
              {isBusy ? (
                <Loader2 className="size-4 animate-spin" aria-hidden="true" />
              ) : isAttached ? (
                <FileText className="size-4" aria-hidden="true" />
              ) : (
                <UploadCloud className="size-4" aria-hidden="true" />
              )}
            </span>
          )}

          <div className="min-w-0 flex-1">
            {file ? (
              <>
                <p className="truncate text-sm font-medium text-foreground" title={file.name}>
                  {file.name}
                </p>
                <p className="text-xs text-muted-foreground">
                  {isBusy ? 'Attaching…' : [isExistingReference ? 'Existing document' : formatBytes(file.size), isAttached ? 'Attached' : null].filter(Boolean).join(' · ')}
                </p>
              </>
            ) : cameraFirst ? (
              <>
                <p id={hintId} className="text-sm font-medium text-foreground">
                  Take a live photo with your camera
                </p>
                <Label htmlFor={id} className="cursor-pointer text-xs text-muted-foreground hover:underline">
                  or choose a file instead
                </Label>
              </>
            ) : (
              <>
                <Label htmlFor={id} className="cursor-pointer text-sm font-medium text-primary hover:underline">
                  Choose a file
                </Label>
                <p id={hintId} className="text-xs text-muted-foreground">
                  {acceptHint(accept)}
                </p>
              </>
            )}
          </div>

          <div className="flex shrink-0 items-center gap-1">
            {isAttached && !isBusy ? (
              <CheckCircle2 className="mr-1 size-4 text-success" aria-hidden="true" />
            ) : null}

            {file ? (
              <>
                <Label
                  htmlFor={id}
                  className={cn(
                    'cursor-pointer transition-colors',
                    cameraFirst
                      ? 'px-1 text-xs text-muted-foreground hover:text-foreground hover:underline'
                      : 'rounded-md border border-input bg-background px-2.5 py-1.5 text-xs font-semibold hover:bg-secondary'
                  )}
                >
                  Replace
                </Label>
                <button
                  type="button"
                  onClick={clear}
                  aria-label={`Remove ${label}`}
                  className="rounded-md p-1.5 text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <Trash2 className="size-4" aria-hidden="true" />
                </button>
              </>
            ) : null}
          </div>
        </div>
      </div>

      {isAttached ? <DocumentAnalysisNote analysis={analysis} /> : null}

      {error ? (
        <p id={errorId} role="alert" className="flex items-start gap-1.5 text-sm font-medium text-destructive">
          <AlertCircle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          <span>{error}</span>
        </p>
      ) : null}
    </div>
  )
}

function DocumentAnalysisNote({ analysis }) {
  if (!analysis) return null

  if (analysis.status === 'analyzing') {
    return (
      <p role="status" className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
        Checking this document…
      </p>
    )
  }

  // Said out loud rather than hidden: a silent failure looks exactly like "AI is off",
  // which makes a billing or key problem on the provider side impossible to spot.
  if (analysis.status === 'error') {
    return (
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
        <p className="flex items-start gap-1.5">
          <AlertCircle className="mt-px size-3.5 shrink-0" aria-hidden="true" />
          <span>
            {analysis.message || 'We couldn’t check this document automatically.'} It will still be sent with your
            application.
          </span>
        </p>
        {analysis.onRetry ? (
          <button
            type="button"
            onClick={analysis.onRetry}
            className="inline-flex items-center gap-1 rounded font-medium text-primary underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <RotateCw className="size-3" aria-hidden="true" />
            Try again
          </button>
        ) : null}
      </div>
    )
  }

  if (analysis.status !== 'done') return null

  if (!analysis.notes.length) {
    return (
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Sparkles className="size-3.5 text-success" aria-hidden="true" />
        Checked — nothing to fix.
      </p>
    )
  }

  return (
    <div role="status" className="rounded-md border border-warning/40 bg-warning/10 p-3 text-sm text-foreground">
      <p className="flex items-center gap-1.5 font-medium text-warning">
        <AlertTriangle className="size-3.5 shrink-0" aria-hidden="true" />
        Please check this document
      </p>
      <ul className="mt-1.5 list-disc space-y-1 pl-5 text-muted-foreground">
        {analysis.notes.map((note) => (
          <li key={note}>{note}</li>
        ))}
      </ul>
      <p className="mt-2 text-xs text-muted-foreground">
        This is an automated check and can be wrong. You can still continue.
      </p>
    </div>
  )
}
