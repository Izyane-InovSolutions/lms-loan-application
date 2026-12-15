import React, { useMemo } from 'react'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { describeFee, describeInterest, formatKwacha, priceLoan } from '@/domain/loanProducts'
import { Field } from '@/shared/ui/workspace'

export function PricingFields({ id, pricing, onChange }) {
  const example = useMemo(
    () =>
      priceLoan(Number(pricing.exampleAmount), Number(pricing.defaultTenure), {
        ...pricing,
        interestRate: Number(pricing.interestRate),
        facilityFee: Number(pricing.facilityFee),
      }),
    [pricing]
  )
  const numberField = (key, label, hint) => (
    <Field id={`${id}-${key}`} label={label} hint={hint}>
      <Input id={`${id}-${key}`} type="number" step="any" value={pricing[key]} onChange={(event) => onChange({ [key]: event.target.value })} />
    </Field>
  )
  const percent = pricing.facilityFeeType === 'percent'
  return (
    <div className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-3">
        {numberField('minAmount', 'Smallest loan (K)')}
        {numberField('maxAmount', 'Largest loan (K)')}
        {numberField('exampleAmount', 'Example amount (K)', 'Used on the website')}
      </div>
      <div className="grid gap-4 sm:grid-cols-3">
        {numberField('minTenure', 'Shortest (months)')}
        {numberField('maxTenure', 'Longest (months)')}
        {numberField('defaultTenure', 'Starting tenure')}
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field id={`${id}-rate`} label="Interest rate (%)">
          <Input
            id={`${id}-rate`}
            type="number"
            step="any"
            value={Number((Number(pricing.interestRate) * 100).toFixed(4))}
            onChange={(event) => onChange({ interestRate: Number(event.target.value) / 100 })}
          />
        </Field>
        <Field id={`${id}-basis`} label="Charged">
          <Select id={`${id}-basis`} value={pricing.interestBasis} onChange={(event) => onChange({ interestBasis: event.target.value })}>
            <option value="loan">Once, on the amount borrowed (flat)</option>
            <option value="month">Every month of the tenure</option>
          </Select>
        </Field>
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field id={`${id}-fee`} label={percent ? 'Facility fee (%)' : 'Facility fee (K)'}>
          <Input
            id={`${id}-fee`}
            type="number"
            step="any"
            value={percent ? Number((Number(pricing.facilityFee) * 100).toFixed(4)) : pricing.facilityFee}
            onChange={(event) =>
              onChange({
                facilityFee: percent ? Number(event.target.value) / 100 : event.target.value,
              })
            }
          />
        </Field>
        <Field id={`${id}-fee-type`} label="Fee type">
          <Select id={`${id}-fee-type`} value={pricing.facilityFeeType} onChange={(event) => onChange({ facilityFeeType: event.target.value, facilityFee: 0 })}>
            <option value="fixed">A fixed amount</option>
            <option value="percent">A percentage of the amount</option>
          </Select>
        </Field>
      </div>
      <div className="rounded-lg bg-muted/50 p-4 text-sm">
        <p className="font-medium text-foreground">
          {formatKwacha(pricing.exampleAmount)} over {pricing.defaultTenure} months: {formatKwacha(Math.round(example.monthly))} a month
        </p>
        <p className="mt-0.5 text-muted-foreground">
          {describeInterest({
            ...pricing,
            interestRate: Number(pricing.interestRate),
          })}{' '}
          interest ({formatKwacha(example.interest)}), fee{' '}
          {describeFee({
            ...pricing,
            facilityFee: Number(pricing.facilityFee),
          })}{' '}
          ({formatKwacha(example.fee)}), total {formatKwacha(example.total)}.
        </p>
      </div>
    </div>
  )
}
