import { Eye, FileText, Loader2, Paperclip, Landmark, Plus, Trash2 } from 'lucide-react'
import { COLLATERAL_REQUIREMENTS, MAX_COLLATERAL_ITEMS, acceptedItems, collateralLendingValue, collateralValue, describeTerms, lendingValue, pledgeTerms, typeLabel } from '@/domain/collateral'
import { formatKwacha } from '@/domain/loanProducts'
import { collateralProofs } from '@/domain/documentSlots'
import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { Badge } from '@/shared/ui/badge'
import { FormField } from '@/shared/form/FormField'

/**
 * Collateral on the Loan terms step: the items pledged and their proof files.
 * Moved verbatim out of WizardStep (WizardSteps.jsx): ctx holds what it read there.
 */
export function makeCollateral(ctx) {
  const {
    addCollateralItem, addCollateralProofs, removeCollateralProofFile, analysisFor, collateralCatalog, loanData, product, removeCollateralItem,
    setPreviewAttachment, updateCollateralItem, validationErrors, activeData, collateralRule, collateralFrom, collateralItems,
  } = ctx

  /**
   * What the applicant pledges, when the product asks: a row per item (the lender's
   * collateral item, a description, the applicant's estimate of its value) with an optional
   * proof each. Each shows what can be lent against it after its type's haircut and LTV.
   */
  const renderCollateral = () => {
    const items = acceptedItems(product, collateralCatalog)
    const groups = collateralCatalog.types.map((type) => ({ type, items: items.filter((item) => item.type === type.key) })).filter((group) => group.items.length)
    const mustCover = collateralRule === 'required' && product.collateral?.mustCover
    const pledged = collateralValue(collateralItems)
    const lending = collateralLendingValue(collateralItems, collateralCatalog)
    const required = collateralRule === 'required'
    return (
      <fieldset className="rounded-lg border bg-card p-5 shadow-soft sm:p-6">
        <legend className="sr-only">Collateral</legend>
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-4">
          <div className="flex items-start gap-3">
            <span className="grid size-9 shrink-0 place-items-center rounded-md bg-accent text-accent-foreground">
              <Landmark className="size-4" aria-hidden="true" />
            </span>
            <div>
              <h2 className="flex items-baseline gap-2 text-base font-semibold tracking-tight">
                Collateral
                <span className={required ? 'text-xs font-medium text-destructive' : 'text-xs font-normal text-muted-foreground'}>
                  {COLLATERAL_REQUIREMENTS[collateralRule]?.label.toLowerCase()}
                </span>
              </h2>
              <p className="mt-1 text-sm text-muted-foreground">
                {collateralFrom
                  ? `Loans of ${formatKwacha(collateralFrom)} or more need security. List what you are pledging and what each item is worth.`
                  : required
                    ? 'This loan needs security. List what you are pledging and what each item is worth.'
                    : 'You can pledge security for this loan. List each item and what it is worth.'}
                {mustCover ? ` Together, their lending value must reach ${formatKwacha(loanData.amount)}.` : ''}
              </p>
            </div>
          </div>
          {collateralItems.length < MAX_COLLATERAL_ITEMS ? (
            <Button type="button" variant="outline" size="sm" onClick={addCollateralItem}>
              <Plus />
              {collateralItems.length ? 'Add another item' : 'Add an item'}
            </Button>
          ) : null}
        </div>

        {validationErrors.collateral ? (
          <p id="field-collateral" tabIndex={-1} role="alert" className="mt-4 text-sm font-medium text-destructive">
            {validationErrors.collateral}
          </p>
        ) : null}

        <div className="mt-5 space-y-4">
          {collateralItems.length ? (
            collateralItems.map((item, index) => {
              const chosen = items.find((entry) => entry.code === item.code)
              return (
                <div key={index} className="rounded-md border border-border bg-secondary/40 p-4">
                  <div className="mb-4 flex items-center justify-between gap-3">
                    <Badge variant="secondary">Item {index + 1}</Badge>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => removeCollateralItem(index)}
                      className="h-8 text-destructive hover:bg-destructive/10 hover:text-destructive"
                    >
                      <Trash2 />
                      Remove
                    </Button>
                  </div>
                  <div className="grid gap-5 md:grid-cols-3">
                    <FormField
                      name={`collateral.items.${index}.code`}
                      label="Collateral"
                      required
                      error={validationErrors[`collateral.items.${index}.code`]}
                      hint={chosen ? `${typeLabel(chosen.type, collateralCatalog)} · ${describeTerms(pledgeTerms(item, collateralCatalog))}` : undefined}
                    >
                      {(field) => (
                        <Select {...field} value={item.code || ''} onChange={(event) => updateCollateralItem(index, 'code', event.target.value)}>
                          <option value="">Select what you’re pledging</option>
                          {groups.map((group) => (
                            <optgroup key={group.type.key} label={group.type.label}>
                              {group.items.map((entry) => (
                                <option key={entry.code} value={entry.code}>
                                  {entry.name}
                                </option>
                              ))}
                            </optgroup>
                          ))}
                        </Select>
                      )}
                    </FormField>
                    <FormField name={`collateral.items.${index}.description`} label="Description" required error={validationErrors[`collateral.items.${index}.description`]} hint="For example make and registration, or plot number.">
                      {(field) => <Input {...field} value={item.description || ''} maxLength={200} onChange={(event) => updateCollateralItem(index, 'description', event.target.value)} />}
                    </FormField>
                    <FormField
                      name={`collateral.items.${index}.value`}
                      label="Estimated value (K)"
                      required
                      error={validationErrors[`collateral.items.${index}.value`]}
                      hint={chosen && Number(item.value) > 0 ? `Lending value ${formatKwacha(lendingValue(item, collateralCatalog))}` : undefined}
                    >
                      {(field) => <Input {...field} inputMode="numeric" value={item.value || ''} placeholder="e.g. 150000" onChange={(event) => updateCollateralItem(index, 'value', event.target.value)} />}
                    </FormField>
                    <div className="md:col-span-3">{renderCollateralProofs(index)}</div>
                  </div>
                </div>
              )
            })
          ) : (
            <p className="text-sm text-muted-foreground">{required ? 'Add at least one item.' : 'No collateral added.'}</p>
          )}
          {collateralItems.length ? (
            <p className="text-sm text-muted-foreground">
              Total pledged: <span className="font-semibold text-foreground">{formatKwacha(pledged)}</span> · lending value{' '}
              <span className="font-semibold text-foreground">{formatKwacha(lending)}</span>
              {mustCover ? ` of ${formatKwacha(loanData.amount)} needed` : ''}
            </p>
          ) : null}
        </div>
      </fieldset>
    )
  }

  /**
   * A pledged item's proof files: as many PDFs and photos as it takes (title deed, white
   * book, valuation, photos of the asset), each checked on its own and verified by the
   * lender's legal officer. Optional.
   */
  const renderCollateralProofs = (index) => {
    const proofs = collateralProofs(activeData.documents, index)
    const error = validationErrors[`documents.collateral.${index}`]
    const inputId = `collateral-proofs-${index}`
    return (
      <div className="space-y-2" id={`field-documents.collateral.${index}`} tabIndex={-1}>
        <div>
          <p className="text-sm font-medium text-foreground">
            Proof of ownership or value <span className="font-normal text-muted-foreground">(optional)</span>
          </p>
          <p className="text-xs text-muted-foreground">Add every document and photo that shows it is yours and what it is worth: a title deed, white book, valuation, invoice, photos. PDFs or photos.</p>
        </div>
        {proofs.length ? (
          <ul className="divide-y rounded-md border bg-card">
            {proofs.map(({ slot, file }, position) => {
              const check = analysisFor(slot)
              return (
                <li key={slot} className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">
                  <FileText className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-foreground">{file.name}</span>
                    <span className="block text-xs text-muted-foreground">
                      {check?.status === 'analyzing' ? (
                        <span className="inline-flex items-center gap-1">
                          <Loader2 className="size-3 animate-spin" aria-hidden="true" />
                          Checking…
                        </span>
                      ) : check?.notes?.length ? (
                        check.notes.map((note) => note.message || note).join(' ')
                      ) : (
                        `${Math.max(1, Math.round(file.size / 1024))} KB`
                      )}
                    </span>
                  </span>
                  <Button type="button" variant="ghost" size="sm" className="h-8" onClick={() => setPreviewAttachment({ label: `Collateral ${index + 1} proof ${position + 1}`, file })}>
                    <Eye />
                    View
                  </Button>
                  <Button type="button" variant="ghost" size="sm" className="h-8 text-destructive hover:bg-destructive/10 hover:text-destructive" onClick={() => removeCollateralProofFile(slot)} aria-label={`Remove ${file.name}`}>
                    <Trash2 />
                  </Button>
                </li>
              )
            })}
          </ul>
        ) : null}
        <label
          htmlFor={inputId}
          className="inline-flex cursor-pointer items-center gap-2 rounded-md border border-dashed border-input px-3 py-2 text-sm font-medium text-foreground hover:bg-muted/40 focus-within:ring-2 focus-within:ring-ring"
        >
          <Paperclip className="size-4" aria-hidden="true" />
          {proofs.length ? 'Add more files' : 'Add files'}
          <input id={inputId} type="file" multiple accept="application/pdf,image/*" className="sr-only" onChange={(event) => addCollateralProofs(index, event)} />
        </label>
        {error ? (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        ) : null}
      </div>
    )
  }

  return { renderCollateral }
}
