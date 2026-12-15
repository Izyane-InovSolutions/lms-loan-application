import React, { useEffect, useState } from 'react'
import { Loader2, Mail } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/shared/ui/dialog'
import { roleDescription, roleLabel } from '@/domain/roles'
import { api } from '@/shared/api/client'
import { Field, FormError, useToast } from '@/shared/ui/workspace'
import { BranchField, ManualLink, PartnerField, staffRoleKeys, takesBranch, takesManager, takesPartner } from './fields.jsx'

const EMPTY_INVITE = { name: '', email: '', role: 'loan_officer', phone: '', managerId: '', partnerId: '', branchId: '' }

export function InviteDialog({ open, onOpenChange, managers, partners = [], branches = [], onInvited }) {
  const notify = useToast()
  const [form, setForm] = useState(EMPTY_INVITE)
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [manualUrl, setManualUrl] = useState(null)

  useEffect(() => {
    if (open) {
      setForm(EMPTY_INVITE)
      setError('')
      setManualUrl(null)
    }
  }, [open])

  const update = (key) => (event) => setForm((prev) => ({ ...prev, [key]: event.target.value }))

  const handleSubmit = async (event) => {
    event.preventDefault()
    setError('')
    setSubmitting(true)
    try {
      const result = await api('/users', {
        method: 'POST',
        body: { ...form, managerId: takesManager(form.role) ? form.managerId || null : null, partnerId: takesPartner(form.role) ? form.partnerId || null : null, branchId: takesBranch(form.role) ? form.branchId || null : null },
      })
      onInvited()
      if (result.emailed) {
        notify(`Invitation sent to ${result.user.email}`)
        onOpenChange(false)
      } else {
        setManualUrl(result.inviteUrl)
      }
    } catch (inviteError) {
      setError(inviteError.message)
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Invite someone</DialogTitle>
          <DialogDescription>They’ll get an email with a link to set their password. The link works for 7 days.</DialogDescription>
        </DialogHeader>
        {manualUrl ? (
          <div className="space-y-4">
            <ManualLink url={manualUrl} />
            <DialogFooter>
              <Button onClick={() => onOpenChange(false)}>Done</Button>
            </DialogFooter>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-4" noValidate>
            <Field id="invite-name" label="Full name">
              <Input id="invite-name" autoFocus value={form.name} onChange={update('name')} />
            </Field>
            <Field id="invite-email" label="Work email">
              <Input id="invite-email" type="email" value={form.email} onChange={update('email')} />
            </Field>
            <Field id="invite-role" label="Role" hint={roleDescription(form.role)}>
              <Select id="invite-role" value={form.role} onChange={update('role')}>
                {staffRoleKeys().map((value) => (
                  <option key={value} value={value}>
                    {roleLabel(value)}
                  </option>
                ))}
              </Select>
            </Field>
            {takesManager(form.role) ? (
              <Field
                id="invite-manager"
                label="Reports to"
                hint={managers.length ? 'Their relationship manager sees the applications they bring in.' : 'Invite a relationship manager first to assign one.'}
              >
                <Select id="invite-manager" value={form.managerId} onChange={update('managerId')}>
                  <option value="">No relationship manager yet</option>
                  {managers.map((manager) => (
                    <option key={manager.id} value={manager.id}>
                      {manager.name}
                    </option>
                  ))}
                </Select>
              </Field>
            ) : null}
            {takesPartner(form.role) ? <PartnerField id="invite-partner" value={form.partnerId} partners={partners} onChange={update('partnerId')} /> : null}
            {takesBranch(form.role) ? <BranchField id="invite-branch" value={form.branchId} branches={branches} onChange={update('branchId')} /> : null}
            <Field id="invite-phone" label="Phone (optional)">
              <Input id="invite-phone" type="tel" autoComplete="off" value={form.phone} onChange={update('phone')} />
            </Field>
            <FormError message={error} />
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button type="submit" disabled={submitting || !form.name.trim() || !form.email.trim()}>
                {submitting ? <Loader2 className="animate-spin" /> : <Mail />}
                Send invitation
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}
