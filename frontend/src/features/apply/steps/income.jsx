import { CheckCircle2, Wallet } from 'lucide-react'
import { formatKwacha } from '@/domain/loanProducts'
import { INCOME_LABELS, compareIncome } from '@/domain/eligibility'
import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { FormField } from '@/shared/form/FormField'
import { FieldGroup } from '@/shared/form/FieldGroup'

/**
 * What they earn, on the Loan terms step, and how it compares with their documents.
 * Moved verbatim out of WizardStep (WizardSteps.jsx): ctx holds what it read there.
 */
export function makeIncome(ctx) {
  const {
    eligibility, documentIncome, loanData, selectedLoanType, setLoanData, validationErrors, documentIncomeValid, documentIncomeProblem, incomeManual,
    setIncomeManual, settling,
  } = ctx

  /**
   * The income they typed against what their documents show (the payslip's net pay, or a
   * business's monthly bank credits): agreed, or flagged with the figure to use instead.
   * Never blocking — the officer sees the same comparison on the case.
   */
  const renderIncomeCheck = () => {
    const check = compareIncome(loanData.income, documentIncome)
    if (!check) return null
    const source = selectedLoanType === 'personal' ? 'payslip' : 'bank statements'
    return check.differs ? (
      <div role="status" className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-warning/40 bg-warning/10 px-4 py-3 text-sm md:col-span-2">
        <span>
          Your {source} {selectedLoanType === 'personal' ? 'shows' : 'show'} <span className="font-semibold">{formatKwacha(check.found)}</span>, but you entered{' '}
          <span className="font-semibold">{formatKwacha(check.stated)}</span>. An officer will compare them before deciding.
        </span>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => {
            // Back to the document's figure (kept in step with it while it is valid).
            if (documentIncomeValid) setIncomeManual(false)
            setLoanData((prev) => ({ ...prev, income: String(Math.floor(check.found)) }))
          }}
        >
          Use {formatKwacha(Math.floor(check.found))}
        </Button>
      </div>
    ) : (
      <p className="text-sm text-success md:col-span-2">Matches your {source} ({formatKwacha(check.found)}).</p>
    )
  }

  /** What they earn (from the loan finder, or entered here): it sets what they qualify for and the largest amount. */
  const renderIncome = () => {
    const words = INCOME_LABELS[selectedLoanType]
    const source = selectedLoanType === 'personal' ? 'payslip' : 'bank statements'
    const setFigure = (field) => (event) => setLoanData((prev) => ({ ...prev, [field]: event.target.value.replace(/[^0-9]/g, '') }))
    return (
      <FieldGroup title="What you earn" description="This decides what you qualify for. We check it against your documents." icon={Wallet} columns={2}>
        {documentIncomeValid && !incomeManual ? (
          // Read from a valid payslip (or bank statements): shown, not typed.
          <div id="field-loanData.income" tabIndex={-1} className="space-y-1.5">
            <p className="text-sm font-medium text-foreground">{words.label} (K)</p>
            <p className="flex items-center gap-2 text-2xl font-bold tracking-tight text-foreground">
              {formatKwacha(Math.floor(documentIncome))}
              <span className="inline-flex items-center gap-1 rounded-full bg-success/10 px-2 py-0.5 text-xs font-medium text-success">
                <CheckCircle2 className="size-3.5" aria-hidden="true" />
                From your {source}
              </span>
            </p>
            <button
              type="button"
              onClick={() => setIncomeManual(true)}
              className="rounded text-sm font-medium text-primary underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              Enter a different figure
            </button>
            {validationErrors['loanData.income'] ? <p role="alert" className="text-sm font-medium text-destructive">{validationErrors['loanData.income']}</p> : null}
          </div>
        ) : (
          <FormField
            name="loanData.income"
            label={`${words.label} (K)`}
            required
            error={validationErrors['loanData.income']}
            hint={documentIncome && documentIncomeProblem && documentIncomeProblem !== 'unread' ? `We couldn’t use the figure on your ${source}: ${documentIncomeProblem} ${words.hint}` : words.hint}
          >
            {(field) => <Input {...field} inputMode="numeric" value={loanData.income || ''} placeholder="e.g. 12000" onChange={setFigure('income')} />}
          </FormField>
        )}
        <FormField name="loanData.commitments" label="Other loan repayments a month (K)" hint={settling ? 'Everything you repay on other loans today, including the ones this loan settles.' : 'What you already repay on other loans. Leave blank if none.'}>
          {(field) => <Input {...field} inputMode="numeric" value={loanData.commitments || ''} placeholder="0" onChange={setFigure('commitments')} />}
        </FormField>
        {documentIncomeValid && !incomeManual ? null : renderIncomeCheck()}
        {eligibility?.status === 'eligible' ? (
          <p className="text-sm text-foreground md:col-span-2">
            You qualify for up to <span className="font-semibold">{formatKwacha(eligibility.maxAmount)}</span>, with repayments of up to {formatKwacha(eligibility.budget)} a month.
          </p>
        ) : eligibility?.status === 'ineligible' ? (
          <p className="text-sm font-medium text-destructive md:col-span-2">{eligibility.reason}</p>
        ) : null}
      </FieldGroup>
    )
  }

  return { renderIncome }
}
