import { CheckCircle2, Wallet } from 'lucide-react'
import { formatKwacha } from '@/domain/loanProducts'
import { INCOME_LABELS } from '@/domain/eligibility'
import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { FormField } from '@/shared/form/FormField'
import { FieldGroup } from '@/shared/form/FieldGroup'

/**
 * "We'll match you", and a chosen loan checked against the documents, on the Loan terms step.
 * Moved verbatim out of WizardStep (WizardSteps.jsx): ctx holds what it read there.
 */
export function makeMatch(ctx) {
  const {
    match, choosingProduct, offeredProducts, onChooseProduct, missingDocuments, stepAt, goToStep, loanData, product, selectedLoanType, setLoanData,
    validationErrors, products,
  } = ctx

  /**
   * "We'll match you": the loan type's products the applicant qualifies for, from their
   * documents (the server runs the product eligibility rules), to choose one from; with
   * what the terms are worked out on — the income the documents show, or the one they type
   * when the documents gave none — and any document the chosen product still needs.
   */
  const renderMatch = () => {
    const words = INCOME_LABELS[selectedLoanType]
    const ready = match.status === 'ready' || match.status === 'refreshing'
    const income = ready ? match.income : null
    const nameOf = (id) => offeredProducts.find((entry) => entry.id === id)?.name || id
    // A reason every loan shares (someone else's name on a payslip, say) is said once, above
    // the list, with the document to replace; each loan then shows only its own.
    const results = ready ? match.products : []
    const noneFit = ready && !results.some((result) => result.status === 'eligible')
    const shared = results.length > 1 && results.every((result) => result.reasons.length) ? results[0].reasons.filter((reason) => results.every((result) => result.reasons.includes(reason))) : []
    const problems = ready ? match.documentProblems || [] : []
    // Only the loans open to them are listed: those they qualify for, those held back only by a
    // document they may continue past, and those still waiting on their income figure.
    const open = results.filter((result) => result.status !== 'ineligible' || result.canContinue)
    const setFigure = (field) => (event) => setLoanData((prev) => ({ ...prev, [field]: event.target.value.replace(/[^0-9]/g, '') }))
    return (
      <>
        <FieldGroup
          title={choosingProduct ? 'The loans you qualify for' : 'Your matched loan'}
          description={choosingProduct ? 'Worked out from the documents you uploaded and your answers. Choose one to set the amount and tenure.' : 'You can still switch to another loan you qualify for.'}
          icon={Wallet}
          columns={2}
        >
          {income?.source === 'documents' ? (
            <p className="text-sm text-foreground md:col-span-2">
              {words.label} from your {selectedLoanType === 'personal' ? 'payslips' : 'bank statements'}: <span className="font-semibold">{formatKwacha(income.income)}</span>
            </p>
          ) : (
            <FormField
              name="loanData.statedIncome"
              label={`${words.label} (K)`}
              required
              error={validationErrors['loanData.income']}
              hint={ready ? `We couldn’t read it from your documents, so we’ll use this and check it later. ${words.hint}` : words.hint}
            >
              {(field) => <Input {...field} inputMode="numeric" value={loanData.statedIncome || ''} placeholder="e.g. 12000" onChange={setFigure('statedIncome')} />}
            </FormField>
          )}
          <FormField name="loanData.commitments" label="Other loan repayments a month (K)" hint="What you already repay on other loans. Leave blank if none.">
            {(field) => <Input {...field} inputMode="numeric" value={loanData.commitments || ''} placeholder="0" onChange={setFigure('commitments')} />}
          </FormField>

          <div className="space-y-2 md:col-span-2" aria-live="polite">
            {validationErrors['loanData.product'] ? (
              <p id="field-loanData.product" tabIndex={-1} role="alert" className="text-sm font-medium text-destructive">
                {validationErrors['loanData.product']}
              </p>
            ) : null}
            {match.status === 'loading' || match.status === 'idle' ? (
              <p className="text-sm text-muted-foreground">Checking which loans you qualify for…</p>
            ) : match.status === 'error' ? (
              <p className="text-sm text-destructive">{match.message}</p>
            ) : (
              <>
                {noneFit || shared.length || problems.length ? (
                  <div className="space-y-2 rounded-md border border-warning/40 bg-warning/10 p-3 text-sm">
                    <p className="font-medium text-foreground">{noneFit ? 'None of our loans fit yet' : 'Worth putting right'}</p>
                    {noneFit && results.some((result) => result.canContinue) ? (
                      <p className="text-muted-foreground">Replace the document below, or choose “Continue anyway” on a loan: an officer will look at the issue before deciding.</p>
                    ) : null}
                    {shared.length ? (
                      <ul className="list-disc space-y-0.5 pl-5 text-foreground">
                        {shared.map((reason) => (
                          <li key={reason}>{reason}</li>
                        ))}
                      </ul>
                    ) : null}
                    {problems.length ? (
                      <ul className="space-y-1">
                        {problems.map((entry) => (
                          <li key={entry.slot}>
                            <span className="font-medium text-foreground">{entry.label}:</span> <span className="text-muted-foreground">{entry.problems.join(' ')}</span>
                          </li>
                        ))}
                      </ul>
                    ) : null}
                    {problems.length ? (
                      <Button type="button" variant="outline" size="sm" onClick={() => goToStep(stepAt('documents'))}>
                        Replace {problems.length === 1 ? 'the document' : 'the documents'}
                      </Button>
                    ) : noneFit ? (
                      <Button type="button" variant="outline" size="sm" onClick={() => goToStep(0)}>
                        Check your answers
                      </Button>
                    ) : null}
                  </div>
                ) : null}
                {open.length ? null : <p className="text-sm text-muted-foreground">None of our loans are open to you on these figures yet.</p>}
                <ul className={open.length ? 'divide-y rounded-md border' : 'hidden'}>
                  {open.map((result) => {
                    const chosen = !choosingProduct && result.id === product.id
                    return (
                      <li key={result.id} className={chosen ? 'bg-primary/5 p-3' : 'p-3'}>
                        <div className="flex flex-wrap items-start justify-between gap-3">
                          <div className="min-w-0">
                            <p className="font-medium text-foreground">{nameOf(result.id)}</p>
                            {result.status === 'eligible' ? (
                              <p className="text-sm text-success">
                                You qualify for up to {formatKwacha(result.maxAmount)}, repaying up to {formatKwacha(result.budget)} a month.
                              </p>
                            ) : result.status === 'ineligible' ? (
                              <p className="text-sm text-muted-foreground">{result.reasons.filter((reason) => !shared.includes(reason)).join(' ') || 'See above.'}</p>
                            ) : (
                              <p className="text-sm text-muted-foreground">Enter your {words.short} to check this one.</p>
                            )}
                            {result.unchecked.length ? <p className="mt-0.5 text-xs text-muted-foreground">Checked later: {result.unchecked.join('; ')}.</p> : null}
                          </div>
                          {result.status === 'eligible' ? (
                            <Button type="button" size="sm" variant={chosen ? 'secondary' : 'default'} disabled={chosen} onClick={() => onChooseProduct(result.id)}>
                              {chosen ? 'Chosen' : 'Choose'}
                            </Button>
                          ) : result.canContinue ? (
                            <div className="flex flex-col items-end gap-1">
                              <Button
                                type="button"
                                size="sm"
                                variant={chosen ? 'secondary' : 'outline'}
                                disabled={chosen}
                                onClick={() => onChooseProduct(result.id, { acceptDocumentIssues: true })}
                              >
                                {chosen ? 'Chosen' : 'Continue anyway'}
                              </Button>
                              <span className="max-w-[14rem] text-right text-xs text-muted-foreground">Up to {formatKwacha(result.maxAmount)}. An officer reviews the document issue first.</span>
                            </div>
                          ) : null}
                        </div>
                      </li>
                    )
                  })}
                </ul>
              </>
            )}
          </div>
        </FieldGroup>

        {missingDocuments.length ? (
          <div id="field-documents.missing" tabIndex={-1} className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-warning/40 bg-warning/10 px-4 py-3 text-sm">
            <span>
              The {product.name} also needs: <span className="font-medium">{missingDocuments.map((document) => document.label).join(', ')}</span>.
            </span>
            <Button type="button" variant="outline" size="sm" onClick={() => goToStep(stepAt('documents'))}>
              Add {missingDocuments.length === 1 ? 'it' : 'them'}
            </Button>
          </div>
        ) : null}
      </>
    )
  }

  /**
   * A loan chosen on the Loan type step, checked against the documents uploaded (the server's
   * product eligibility rules, as for "we'll match you"). When they rule it out, the loans of
   * its type the documents do qualify them for are offered instead. Never blocking: the
   * officer sees the same checks on the case.
   */
  const renderDocumentCheck = () => {
    const ready = match.status === 'ready' || match.status === 'refreshing'
    if (match.status === 'loading') return <p className="text-sm text-muted-foreground">Checking your documents against this loan…</p>
    if (!ready) return null
    const own = match.products.find((result) => result.id === product.id)
    if (!own || own.status === 'unknown') return null
    const nameOf = (id) => products.find((entry) => entry.id === id)?.name || id
    if (own.status === 'eligible') {
      return (
        <p role="status" className="flex items-start gap-2 rounded-md bg-success/10 px-4 py-3 text-sm text-foreground">
          <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true" />
          <span>
            Your documents qualify you for the {product.name}, up to <span className="font-semibold">{formatKwacha(own.maxAmount)}</span>.
          </span>
        </p>
      )
    }
    const alternatives = match.products.filter((result) => result.id !== product.id && result.status === 'eligible')
    const problems = match.documentProblems || []
    return (
      <div role="status" className="space-y-3 rounded-lg border border-warning/40 bg-warning/10 p-4 text-sm">
        <div>
          <p className="font-semibold text-foreground">Your documents don’t meet the {product.name}’s requirements</p>
          {own.reasons.length ? (
            <ul className="mt-1 list-disc space-y-0.5 pl-5 text-foreground">
              {own.reasons.map((reason) => (
                <li key={reason}>{reason}</li>
              ))}
            </ul>
          ) : null}
        </div>
        {problems.length ? (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-muted-foreground">
              {problems.map((entry) => `${entry.label}: ${entry.problems.join(' ')}`).join(' ')}
            </span>
            <Button type="button" variant="outline" size="sm" onClick={() => goToStep(stepAt('documents'))}>
              Replace {problems.length === 1 ? 'the document' : 'the documents'}
            </Button>
          </div>
        ) : null}
        {alternatives.length ? (
          <div>
            <p className="font-medium text-foreground">Based on your documents, you qualify for:</p>
            <ul className="mt-2 divide-y rounded-md border bg-card">
              {alternatives.map((result) => (
                <li key={result.id} className="flex flex-wrap items-center justify-between gap-3 p-3">
                  <span>
                    <span className="block font-medium text-foreground">{nameOf(result.id)}</span>
                    <span className="block text-success">
                      Up to {formatKwacha(result.maxAmount)}, repaying up to {formatKwacha(result.budget)} a month.
                    </span>
                  </span>
                  <Button type="button" size="sm" onClick={() => onChooseProduct(result.id)}>
                    Switch to this loan
                  </Button>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <p className="text-muted-foreground">None of our other loans of this type fit your documents either. You can still apply: an officer will look at it.</p>
        )}
      </div>
    )
  }

  return { renderMatch, renderDocumentCheck }
}
