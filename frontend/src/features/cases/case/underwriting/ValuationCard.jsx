import React, { useEffect, useState } from 'react'
import { Eye, Loader2, Save } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { itemLabel } from '@/domain/collateral'
import { VALUATION_METHODS } from '@/domain/underwriting'
import { FormError, Panel, money, timeAgo } from '@/shared/ui/workspace'
import { textareaClass, today, SectionState, Missing, Labelled, Facts, SubHeading, FilePicker } from './parts'

const valuationForm = (valuation, item, catalog) => ({
  asset: {
    type: valuation?.asset?.type || itemLabel(item, catalog),
    assetId: valuation?.asset?.assetId || item.code || '',
    owner: valuation?.asset?.owner || '',
    description: valuation?.asset?.description || String(item.description || '').trim(),
    location: valuation?.asset?.location || '',
  },
  valuationAmount: valuation?.valuationAmount ?? '',
  method: valuation?.method || '',
  marketValue: valuation?.marketValue ?? '',
  forcedSaleValue: valuation?.forcedSaleValue ?? '',
  valuedOn: valuation?.valuedOn || '',
  valuer: valuation?.valuer || '',
  valuerCompany: valuation?.valuerCompany || '',
  valuerLicence: valuation?.valuerLicence || '',
  valuerContact: valuation?.valuerContact || '',
  remark: valuation?.remark || '',
})

const valuationErrors = (values) => {
  const errors = {}
  if (String(values.asset.description).trim().length < 3) errors.description = 'Describe the asset.'
  const market = Number(values.marketValue)
  if (!(market > 0)) errors.marketValue = 'Enter the market value.'
  if (values.forcedSaleValue !== '' && Number(values.forcedSaleValue) > market) errors.forcedSaleValue = 'Can’t be more than the market value.'
  if (!values.valuedOn) errors.valuedOn = 'Enter the valuation date.'
  else if (values.valuedOn > today()) errors.valuedOn = 'Can’t be in the future.'
  return errors
}

/** One asset's valuation: its details, the valuer's report (first), the figures and a remark. */
export function ValuationCard({ item, valuation, entry, catalog, editable, report, onView, onSave, onUpload }) {
  const [values, setValues] = useState(() => valuationForm(valuation, item, catalog))
  const [tried, setTried] = useState(false)
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState('')
  // A save starts the form again from what is saved; attaching the report keeps what is typed.
  useEffect(() => {
    setValues(valuationForm(valuation, item, catalog))
    setTried(false)
  }, [valuation?.at])

  const run = async (key, fn) => {
    setBusy(key)
    setError('')
    try {
      await fn()
    } catch (runError) {
      setError(runError.message)
    } finally {
      setBusy(null)
    }
  }
  const setAsset = (key) => (event) => setValues((prev) => ({ ...prev, asset: { ...prev.asset, [key]: event.target.value } }))
  const set = (key) => (event) => setValues((prev) => ({ ...prev, [key]: event.target.value }))
  const errors = tried ? valuationErrors(values) : {}
  const hasReport = Boolean(valuation?.reportId)
  const methodLabel = VALUATION_METHODS.find(([key]) => key === valuation?.method)?.[1]

  const save = (event) => {
    event.preventDefault()
    setTried(true)
    if (Object.keys(valuationErrors(values)).length) return
    run('save', () => onSave(values))
  }

  const reportRow = (
    <div className="flex flex-col gap-2 rounded-md border bg-muted/20 p-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="min-w-0 text-sm">
        <p className="font-medium text-foreground">Valuation report</p>
        <p className="text-xs text-muted-foreground [overflow-wrap:anywhere]">
          {report ? `${report.filename} · added ${timeAgo(report.createdAt)}` : editable ? 'Attach it first: PDF, JPG or PNG, up to 20 MB.' : 'Not attached.'}
        </p>
      </div>
      <div className="flex shrink-0 flex-wrap gap-2">
        {report ? (
          <Button type="button" variant="outline" size="sm" className="h-8 px-3 text-xs" onClick={() => onView(report)}>
            <Eye />
            View
          </Button>
        ) : null}
        {editable ? <FilePicker label={hasReport ? 'Replace' : 'Attach report'} variant={hasReport ? 'outline' : 'primary'} busy={busy === 'upload'} onFile={(file) => run('upload', () => onUpload(file))} /> : null}
      </div>
    </div>
  )

  if (!editable) {
    return (
      <Panel title="Asset valuation" action={<SectionState complete={entry?.complete} missing={entry?.missing} earlier={entry?.earlier} />}>
        <div className="space-y-4">
          <Missing entry={entry} />
          <Facts
            rows={[
              ['Asset type', valuation?.asset?.type || itemLabel(item, catalog)],
              ['Asset ID', valuation?.asset?.assetId || item.code],
              ['Registered owner', valuation?.asset?.owner],
              ['Location', valuation?.asset?.location],
              ['Description', valuation?.asset?.description || item.description],
            ]}
          />
          {reportRow}
          {Number(valuation?.marketValue) > 0 ? (
            <Facts
              rows={[
                ['Market value', money(valuation.marketValue)],
                ['Forced-sale value', valuation.forcedSaleValue ? money(valuation.forcedSaleValue) : null],
                ['Valuation amount', valuation.valuationAmount ? money(valuation.valuationAmount) : null],
                ['Method', methodLabel],
                ['Valued on', valuation.valuedOn],
                ['Valuer', [valuation.valuer, valuation.valuerCompany].filter(Boolean).join(', ')],
                ['Licence no.', valuation.valuerLicence],
                ['Contact', valuation.valuerContact],
                ['Remark', valuation.remark],
              ]}
            />
          ) : (
            <p className="text-sm text-muted-foreground">Not valued yet.</p>
          )}
        </div>
      </Panel>
    )
  }

  return (
    <Panel title="Asset valuation" action={<SectionState complete={entry?.complete} missing={entry?.missing} earlier={entry?.earlier} />}>
      <form onSubmit={save} noValidate className="space-y-4">
        <Missing entry={entry} />
        <div className="grid items-start gap-x-8 gap-y-5 lg:grid-cols-2">
        <div className="space-y-3">
          <SubHeading>Asset details</SubHeading>
          <div className="grid gap-3 sm:grid-cols-2">
            <Labelled label="Asset type">
              <Input value={values.asset.type} onChange={setAsset('type')} className="h-9 text-sm" />
            </Labelled>
            <Labelled label="Asset ID (optional)">
              <Input value={values.asset.assetId} onChange={setAsset('assetId')} className="h-9 text-sm" placeholder="e.g. plate or plot number" />
            </Labelled>
            <Labelled label="Registered owner (optional)">
              <Input autoCapitalize="words" value={values.asset.owner} onChange={setAsset('owner')} className="h-9 text-sm" />
            </Labelled>
            <Labelled label="Location (optional)">
              <Input autoCapitalize="words" value={values.asset.location} onChange={setAsset('location')} className="h-9 text-sm" />
            </Labelled>
            <Labelled label="Description" error={errors.description} className="sm:col-span-2">
              <textarea rows={2} value={values.asset.description} onChange={setAsset('description')} maxLength={500} className={textareaClass} />
            </Labelled>
          </div>
        </div>

        <div className="space-y-4">
        {reportRow}

        <fieldset disabled={!hasReport} className="space-y-3 disabled:opacity-60">
          <SubHeading>Valuation</SubHeading>
          <div className="grid gap-3 sm:grid-cols-2">
            <Labelled label="Market value (K)" error={errors.marketValue}>
              <Input inputMode="decimal" value={values.marketValue} onChange={set('marketValue')} className="h-9 text-sm" />
            </Labelled>
            <Labelled label="Forced-sale value (K, optional)" error={errors.forcedSaleValue}>
              <Input inputMode="decimal" value={values.forcedSaleValue} onChange={set('forcedSaleValue')} className="h-9 text-sm" />
            </Labelled>
            <Labelled label="Valuation amount (K, optional)">
              <Input inputMode="decimal" value={values.valuationAmount} onChange={set('valuationAmount')} className="h-9 text-sm" />
            </Labelled>
            <Labelled label="Method">
              <Select value={values.method} onChange={set('method')} className="h-9 text-sm">
                <option value="">Choose…</option>
                {VALUATION_METHODS.map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </Select>
            </Labelled>
            <Labelled label="Valuation date" error={errors.valuedOn}>
              <Input type="date" max={today()} value={values.valuedOn} onChange={set('valuedOn')} className="h-9 text-sm" />
            </Labelled>
            <Labelled label="Valuer name (optional)">
              <Input autoCapitalize="words" value={values.valuer} onChange={set('valuer')} className="h-9 text-sm" />
            </Labelled>
            <Labelled label="Valuer company (optional)">
              <Input autoCapitalize="words" value={values.valuerCompany} onChange={set('valuerCompany')} className="h-9 text-sm" />
            </Labelled>
            <Labelled label="Licence no. (optional)">
              <Input value={values.valuerLicence} onChange={set('valuerLicence')} className="h-9 text-sm" />
            </Labelled>
            <Labelled label="Contact (optional)" className="sm:col-span-2">
              <Input value={values.valuerContact} onChange={set('valuerContact')} className="h-9 text-sm" placeholder="Phone or email" />
            </Labelled>
          </div>
        </fieldset>
        </div>
        </div>
        <Labelled label="Remark (optional)">
          <textarea rows={2} value={values.remark} onChange={set('remark')} maxLength={1000} disabled={!hasReport} className={textareaClass} />
        </Labelled>

        <FormError message={error} />
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" size="sm" disabled={!hasReport || Boolean(busy)}>
            {busy === 'save' ? <Loader2 className="animate-spin" /> : <Save />}
            Save valuation
          </Button>
          {!hasReport ? <p className="text-xs text-muted-foreground">Attach the valuation report first.</p> : valuation?.byName ? <p className="text-xs text-muted-foreground">Saved by {valuation.byName}, {timeAgo(valuation.at)}</p> : null}
        </div>
      </form>
    </Panel>
  )
}
