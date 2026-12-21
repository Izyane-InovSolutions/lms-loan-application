import { CheckCircle2, FileSearch, Wallet } from 'lucide-react'
import { describeInterest, formatKwacha, subcategoryOf } from '@/domain/loanProducts'
import { cn } from '@/shared/lib/utils'
import { Button } from '@/shared/ui/button'
import { FieldGroup } from '@/shared/form/FieldGroup'
import { MouBadge, isMouProduct } from '@/shared/ui/MouBadge'
import { LoanPurpose } from '../components/LoanPurpose'

/**
 * The Loan type step: the loans to choose from, or the one chosen on the landing page.
 * Moved verbatim out of WizardStep (WizardSteps.jsx): ctx holds what it read there.
 */
export function makeLoanType(ctx) {
  const { onSelectProduct, onExploreProducts, product, selectedLoanType, products, loanTypes, confirmChosenProduct } = ctx
  const { purposeCatalog, purpose, activeData, ownLoans, validationErrors, getUploadStatus, purposeActions } = ctx

  /**
   * The Loan type step: the loans of this form, by loan type, and each type's "we'll match
   * you" application. The next step asks for the documents of the loan chosen here.
   */
  const renderLoanType = () => (
    <div className="grid gap-6">
      {renderLoanChoice()}
      {purposeActions ? (
        <LoanPurpose
          catalog={purposeCatalog}
          purpose={purpose}
          product={product}
          documents={activeData.documents}
          ownLoans={ownLoans}
          errors={validationErrors}
          getUploadStatus={getUploadStatus}
          actions={purposeActions}
        />
      ) : null}
    </div>
  )

  const renderLoanChoice = () => {
    // Picked on the landing page: that loan to confirm, and the rest only if they ask.
    if (confirmChosenProduct && products.some((entry) => entry.id === product.id)) return renderChosenProduct()
    const types = loanTypes.filter((type) => type.form === selectedLoanType && products.some((entry) => !entry.matching && entry.loanType === type.key))
    const card = (option, body) => {
      const chosen = option.id === product.id
      return (
        <button
          key={option.id}
          type="button"
          role="radio"
          aria-checked={chosen}
          onClick={() => onSelectProduct(option.id)}
          className={cn(
            'flex h-full flex-col gap-1 rounded-lg border bg-card p-4 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
            option.matching && 'border-dashed',
            chosen ? 'border-primary ring-1 ring-primary' : 'hover:bg-muted/40'
          )}
        >
          {body}
        </button>
      )
    }
    return (
      <div className="grid gap-6">
        {types.map((type) => {
          const options = products.filter((entry) => !entry.matching && entry.loanType === type.key)
          const matcher = products.find((entry) => entry.matching && entry.loanType === type.key)
          return (
            <FieldGroup key={type.key} title={type.label} description="Choose the loan you are applying for. The next step asks for the documents it needs." icon={Wallet} columns={2}>
              <div role="radiogroup" aria-label={type.label} className="grid gap-3 md:col-span-2 md:grid-cols-2">
                {options.map((option) => {
                  const required = (option.documents || []).filter((document) => document.required).length
                  return card(
                    option,
                    <>
                      <span className="flex items-start justify-between gap-2">
                        <span className="font-semibold text-foreground">{option.name}</span>
                        {option.id === product.id ? <CheckCircle2 className="size-5 shrink-0 text-primary" aria-hidden="true" /> : null}
                      </span>
                      <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{subcategoryOf(option, loanTypes)?.label}</span>
                      {isMouProduct(option) ? <MouBadge partnerName={option.preApproval.partnerName} className="self-start" /> : null}
                      {option.description ? <span className="text-sm text-muted-foreground">{option.description}</span> : null}
                      <span className="mt-2 text-sm text-foreground">
                        {formatKwacha(option.minAmount)} – {formatKwacha(option.maxAmount)} · {option.minTenure} to {option.maxTenure} months
                      </span>
                      <span className="text-xs text-muted-foreground">
                        Interest {describeInterest(option)} · {required} {required === 1 ? 'document' : 'documents'} to upload
                      </span>
                    </>
                  )
                })}
                {matcher
                  ? card(
                      matcher,
                      <>
                        <span className="flex items-start justify-between gap-2">
                          <span className="flex items-center gap-2 font-semibold text-foreground">
                            <FileSearch className="size-4 text-primary" aria-hidden="true" />
                            Not sure which? We’ll match you
                          </span>
                          {matcher.id === product.id ? <CheckCircle2 className="size-5 shrink-0 text-primary" aria-hidden="true" /> : null}
                        </span>
                        <span className="text-sm text-muted-foreground">
                          Upload your documents and we show the {type.label.toLowerCase()} they qualify you for, so you can choose one.
                        </span>
                      </>
                    )
                  : null}
              </div>
            </FieldGroup>
          )
        })}
      </div>
    )
  }

  /** The loan picked on the landing page, to confirm before the documents it needs; "See other loans" lists them all. */
  const renderChosenProduct = () => {
    const required = (product.documents || []).filter((document) => document.required).length
    return (
      <FieldGroup title="Your loan" description="You chose this loan on our website. The next step asks for the documents it needs." icon={Wallet} columns={2}>
        <div className="flex flex-col gap-4 rounded-lg border border-primary bg-card p-5 ring-1 ring-primary md:col-span-2 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0 space-y-1.5">
            <p className="flex flex-wrap items-center gap-2">
              <CheckCircle2 className="size-5 shrink-0 text-primary" aria-hidden="true" />
              <span className="text-lg font-semibold text-foreground">{product.matching ? 'We’ll match you to a loan' : product.name}</span>
              {isMouProduct(product) ? <MouBadge partnerName={product.preApproval.partnerName} /> : null}
            </p>
            {!product.matching ? <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{subcategoryOf(product, loanTypes)?.label}</p> : null}
            {product.description ? <p className="text-sm text-muted-foreground">{product.description}</p> : null}
            {!product.matching ? (
              <>
                <p className="pt-1 text-sm text-foreground">
                  {formatKwacha(product.minAmount)} – {formatKwacha(product.maxAmount)} · {product.minTenure} to {product.maxTenure} months
                </p>
                <p className="text-xs text-muted-foreground">
                  Interest {describeInterest(product)} · {required} {required === 1 ? 'document' : 'documents'} to upload
                </p>
              </>
            ) : null}
          </div>
          <Button type="button" variant="outline" size="sm" className="shrink-0 self-start" onClick={onExploreProducts}>
            See other loans
          </Button>
        </div>
      </FieldGroup>
    )
  }

  return { renderLoanType }
}
