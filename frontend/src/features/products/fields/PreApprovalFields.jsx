import React from 'react'
import { AlertTriangle } from 'lucide-react'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { Field } from '@/shared/ui/workspace'
import { Toggle as SettingToggle } from '@/features/settings'

/** Whether a personal-loan product is pre-approved for one partner's employees (src/domain/partners.js), and up to what amount. */
export function PreApprovalFields({ id, preApproval, partners, onChange }) {
  return (
    <div className="space-y-4">
      <SettingToggle
        id={`${id}-pre-approval`}
        label="Pre-approved for a partner’s employees"
        description={
          preApproval.enabled
            ? 'Applications skip appraisal, review and approval. Collateral, or an amount above the limit, sends one through the usual review instead.'
            : 'Off: applications go through the usual review.'
        }
        checked={Boolean(preApproval.enabled)}
        onChange={(enabled) => onChange({ enabled, partnerId: enabled ? preApproval.partnerId || partners[0]?.id || null : null })}
      />
      {preApproval.enabled ? (
        partners.length ? (
          <div className="grid gap-4 sm:grid-cols-2">
            <Field id={`${id}-partner`} label="Partner">
              <Select id={`${id}-partner`} value={preApproval.partnerId || ''} onChange={(event) => onChange({ partnerId: event.target.value })}>
                {partners.map((partner) => (
                  <option key={partner.id} value={partner.id}>
                    {partner.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field id={`${id}-pre-approval-limit`} label="Pre-approved limit (K)" hint="Optional. Larger amounts go through the usual review.">
              <Input
                id={`${id}-pre-approval-limit`}
                type="number"
                min="1"
                value={preApproval.maxAmount ?? ''}
                onChange={(event) => onChange({ maxAmount: event.target.value === '' ? null : event.target.value })}
              />
            </Field>
          </div>
        ) : (
          <p className="flex items-start gap-2 rounded-md bg-warning/10 p-3 text-sm text-warning">
            <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            Add the partner first, under Settings → Partners.
          </p>
        )
      ) : null}
    </div>
  )
}
