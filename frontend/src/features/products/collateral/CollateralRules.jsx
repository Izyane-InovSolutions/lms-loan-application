import React from 'react'
import { Input } from '@/shared/ui/input'
import { cn } from '@/shared/lib/utils'
import { formatKwacha } from '@/domain/loanProducts'
import { COLLATERAL_REQUIREMENTS } from '@/domain/collateral'
import { Field } from '@/shared/ui/workspace'

export function CollateralRules({ id, product, types, onChange }) {
  const rules = product.collateral
  const active = types.filter((type) => !type.retired)
  const off = rules.requirement === 'none'
  const byAmount = rules.requirement === 'amount'
  const from = Number(rules.requiredFrom)
  return (
    <div className="space-y-5">
      <fieldset className="space-y-2">
        <legend className="text-sm font-medium text-foreground">Collateral is</legend>
        <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
          {Object.entries(COLLATERAL_REQUIREMENTS).map(([key, entry]) => (
            <label
              key={key}
              className={cn('flex cursor-pointer flex-col rounded-lg border p-3 text-sm', rules.requirement === key ? 'border-primary bg-primary/5 ring-1 ring-primary' : 'hover:bg-muted/40')}
            >
              <input type="radio" name="collateral-requirement" value={key} checked={rules.requirement === key} onChange={() => onChange({ requirement: key })} className="sr-only" />
              <span className="font-medium text-foreground">{entry.label}</span>
              <span className="mt-0.5 text-xs text-muted-foreground">{entry.hint}</span>
            </label>
          ))}
        </div>
      </fieldset>
      {byAmount ? (
        <Field
          id={`${id}-collateral-from`}
          label="Required from (K)"
          hint={
            from > Number(product.maxAmount)
              ? `Above this product’s largest loan (${formatKwacha(product.maxAmount)}), so no applicant will be asked.`
              : from > 0
                ? `Loans of ${formatKwacha(from)} or more need collateral; smaller ones aren’t asked.`
                : 'The loan amount from which applicants must pledge collateral.'
          }
        >
          <Input
            id={`${id}-collateral-from`}
            type="number"
            step="any"
            className="max-w-[12rem]"
            value={rules.requiredFrom ?? ''}
            onChange={(event) =>
              onChange({
                requiredFrom: event.target.value === '' ? null : Number(event.target.value),
              })
            }
          />
        </Field>
      ) : null}
      {!off ? (
        <>
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium text-foreground">Accepted types</legend>
            <p className="text-xs text-muted-foreground">Applicants pick from the items of these types. Tick none to accept every active type.</p>
            <div className="grid gap-1.5 sm:grid-cols-2">
              {active.map((type) => (
                <label key={type.key} className="flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2 text-sm hover:bg-muted/40">
                  <input
                    type="checkbox"
                    checked={rules.types.includes(type.key)}
                    onChange={(event) =>
                      onChange({
                        types: event.target.checked ? [...rules.types, type.key] : rules.types.filter((key) => key !== type.key),
                      })
                    }
                    className="size-4 accent-primary"
                  />
                  {type.label}
                </label>
              ))}
            </div>
          </fieldset>
          {rules.requirement !== 'optional' ? (
            <label className="flex cursor-pointer items-start gap-2 text-sm">
              <input type="checkbox" checked={Boolean(rules.mustCover)} onChange={(event) => onChange({ mustCover: event.target.checked })} className="mt-0.5 size-4 accent-primary" />
              <span>
                <span className="font-medium text-foreground">Lending value must cover the loan</span>
                <span className="block text-xs text-muted-foreground">
                  Each item’s lending value is the applicant’s value, less its type’s haircut, times its loan-to-value ratio. Together they must reach the amount borrowed.
                </span>
              </span>
            </label>
          ) : null}
        </>
      ) : null}
    </div>
  )
}
