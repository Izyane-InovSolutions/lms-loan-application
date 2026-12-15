import React, { useState } from 'react'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { APPLICANT_FORMS, INTEREST_TYPES, formatKwacha, subcategoryOf } from '@/domain/loanProducts'
import { INCOME_LABELS, eligibilityFor, productTags } from '@/domain/eligibility'
import { Field } from '@/shared/ui/workspace'
import { PurposeField } from '../ProductEditor.jsx'

/**
 * A product's purpose, interest type and eligibility (src/domain/eligibility.js), with its
 * classification worked out from its settings and a worked example of who qualifies.
 */
export function EligibilityFields({ product, loanTypes, onChange }) {
  const words = INCOME_LABELS[product.form]
  const rules = product.eligibility
  const setRule = (changes) => onChange({ eligibility: { ...rules, ...changes } })
  const [example, setExample] = useState(product.form === 'personal' ? 10000 : 50000)
  // The editor holds what is typed; the calculation needs numbers.
  const priced = {
    ...product,
    interestRate: Number(product.interestRate),
    facilityFee: Number(product.facilityFee),
    minAmount: Number(product.minAmount),
    maxAmount: Number(product.maxAmount),
    maxTenure: Number(product.maxTenure),
    eligibility: {
      minIncome: null,
      repaymentShare: Number(rules.repaymentShare) || 0,
    },
  }
  const result = eligibilityFor(priced, { income: example })
  return (
    <div className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Field id={`${product.id}-loan-type`} label="Loan category" hint={`Categories using the ${APPLICANT_FORMS[product.form].label.toLowerCase()} form.`}>
          <Select id={`${product.id}-loan-type`} value={product.loanType} onChange={(event) => onChange({ loanType: event.target.value, subcategory: null })}>
            {loanTypes
              .filter((type) => type.form === product.form)
              .map((type) => (
                <option key={type.key} value={type.key}>
                  {type.label}
                </option>
              ))}
          </Select>
        </Field>
        <Field id={`${product.id}-subcategory`} label="Sub category">
          <Select id={`${product.id}-subcategory`} value={subcategoryOf(product, loanTypes)?.key || ''} onChange={(event) => onChange({ subcategory: event.target.value })}>
            {(loanTypes.find((type) => type.key === product.loanType)?.subcategories || []).map((entry) => (
              <option key={entry.key} value={entry.key}>
                {entry.label}
              </option>
            ))}
          </Select>
        </Field>
        <PurposeField id={`${product.id}-purpose`} form={product.form} purpose={product.purpose || ''} customPurpose={product.customPurpose || ''} onChange={onChange} />
        <Field id={`${product.id}-interest-type`} label="Interest">
          <Select id={`${product.id}-interest-type`} value={product.interestType || 'fixed'} onChange={(event) => onChange({ interestType: event.target.value })}>
            {Object.entries(INTEREST_TYPES).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      <p className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
        Shown as
        {productTags(priced).map((tag) => (
          <span key={tag} className="rounded-full bg-muted px-2 py-0.5 font-medium text-foreground">
            {tag}
          </span>
        ))}
        <span>(from its collateral, longest tenure and interest).</span>
      </p>
      <p className="text-sm text-muted-foreground">
        Who qualifies for it by {words.short} is set in{' '}
        <a href="/admin/rules" className="font-medium text-primary hover:underline">
          Policy rules
        </a>
        , in the {product.form === 'personal' ? 'Personal' : 'Business'} Policy: a rule such as “{product.form === 'personal' ? 'Net monthly pay' : 'Average monthly bank credits'} is less than K5,000
        → not eligible for {product.name || 'this loan'}”. Here: how much of it may go to repayments, which sets how much they can borrow.
      </p>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field id={`${product.id}-share`} label="Share of income for repayments (%)" hint={`The most of their ${words.short} all their loan repayments may take, this one included.`}>
          <Input
            id={`${product.id}-share`}
            type="number"
            step="any"
            value={Number((Number(rules.repaymentShare) * 100).toFixed(2))}
            onChange={(event) => setRule({ repaymentShare: Number(event.target.value) / 100 })}
          />
        </Field>
      </div>
      <div className="flex flex-wrap items-center gap-2 rounded-lg bg-muted/50 p-4 text-sm">
        <label htmlFor={`${product.id}-example-income`} className="text-muted-foreground">
          An applicant with {words.short} of K
        </label>
        <Input id={`${product.id}-example-income`} type="number" value={example} onChange={(event) => setExample(Number(event.target.value) || 0)} className="h-8 w-28 text-sm" />
        <span className="text-muted-foreground">and no other loans</span>
        <span className="font-medium text-foreground">
          {result.status === 'eligible'
            ? `could borrow up to ${formatKwacha(result.maxAmount)} (budget ${formatKwacha(result.budget)} a month), if the policy’s net pay bands let them have it.`
            : result.status === 'ineligible'
              ? `couldn’t borrow it: ${result.reason}`
              : ''}
        </span>
      </div>
    </div>
  )
}
