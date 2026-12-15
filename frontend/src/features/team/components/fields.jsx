import React, { useState } from 'react'
import { Check, Copy } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { Select } from '@/shared/ui/select'
import { registeredRoles, roleHas } from '@/domain/roles'
import { Field } from '@/shared/ui/workspace'

// Every staff role in the workspace, custom ones included, as the auth provider loaded them.
export const staffRoleKeys = () => registeredRoles().map((role) => role.key)

// Who gets a "reports to" picker: people who bring business in without leading a team (agents).
export const takesManager = (role) => roleHas(role, 'applications.assist') && !roleHas(role, 'team.lead')

// Who belongs to an MoU partner: members of a role with the "partner" scope (src/domain/partners.js).
export const takesPartner = (role) => registeredRoles().find((entry) => entry.key === role)?.scope === 'partner'
// Administrators and partner staff see past branches, so a branch would mean nothing for them.
export const takesBranch = (role) => role !== 'admin' && !takesPartner(role)

/** The MoU partner a partner's staff member works for. */
export function PartnerField({ id, value, partners, onChange }) {
  return (
    <Field id={id} label="Partner" hint={partners.length ? 'They see and answer only this partner’s requests.' : 'Add the partner first, under Settings → Partners.'}>
      <Select id={id} value={value} onChange={onChange}>
        <option value="">Choose the partner</option>
        {partners.map((partner) => (
          <option key={partner.id} value={partner.id}>
            {partner.name}
          </option>
        ))}
      </Select>
    </Field>
  )
}

/** The branch a member of staff works from; none sees every branch. A retired one stays listed for those already on it. */
export function BranchField({ id, value, branches, onChange, disabled = false }) {
  const active = branches.filter((branch) => branch.active !== false)
  const retired = branches.find((branch) => branch.id === value && branch.active === false)
  return (
    <Field id={id} label="Branch" hint={branches.length ? 'With a branch, they see only that branch’s applications.' : 'Add branches under Branches.'}>
      <Select id={id} value={value} onChange={onChange} disabled={disabled}>
        <option value="">No branch — sees every branch</option>
        {retired ? (
          <option value={retired.id} disabled>
            {retired.name} (retired)
          </option>
        ) : null}
        {active.map((branch) => (
          <option key={branch.id} value={branch.id}>
            {branch.name}
          </option>
        ))}
      </Select>
    </Field>
  )
}

// Who gets an approval band: anyone who reviews or decides cases.
export const hasApprovalBand = (role) => roleHas(role, 'cases.work') || roleHas(role, 'cases.decide')

/** Shown when an email could not be sent, so the admin can pass the link on themselves. */
export function ManualLink({ url }) {
  const [copied, setCopied] = useState(false)
  return (
    <div className="rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm">
      <p className="text-foreground">We couldn’t send the email. Copy this link and send it to them directly — it works once.</p>
      <div className="mt-2 flex items-center gap-2">
        <code className="min-w-0 flex-1 truncate rounded bg-background px-2 py-1.5 text-xs">{url}</code>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => navigator.clipboard.writeText(url).then(() => setCopied(true)).catch(() => {})}
        >
          {copied ? <Check /> : <Copy />}
          {copied ? 'Copied' : 'Copy'}
        </Button>
      </div>
    </div>
  )
}
