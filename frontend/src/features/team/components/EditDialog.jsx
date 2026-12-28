import React, { useEffect, useState } from 'react'
import { Loader2, Mail, Trash2 } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/shared/ui/dialog'
import { roleDescription, roleLabel } from '@/domain/roles'
import { Field, FormError, useToast } from '@/shared/ui/workspace'
import { useDeleteUser, useSendPasswordLink, useUpdateUser } from '../api.js'
import { BranchField, ManualLink, PartnerField, hasApprovalBand, staffRoleKeys, takesBranch, takesManager, takesPartner } from './fields.jsx'

export function EditDialog({ person, viewer, managers, partners = [], branches = [], onClose }) {
  const notify = useToast()
  const updateUser = useUpdateUser()
  const deleteUser = useDeleteUser()
  const sendPasswordLink = useSendPasswordLink()
  const [form, setForm] = useState(null)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [sendingLink, setSendingLink] = useState(false)
  const [manualUrl, setManualUrl] = useState(null)
  const [confirmingDelete, setConfirmingDelete] = useState(false)

  useEffect(() => {
    if (person) {
      setConfirmingDelete(false)
      setForm({
        name: person.name,
        phone: person.phone || '',
        role: person.role,
        managerId: person.managerId || '',
        partnerId: person.partnerId || '',
        branchId: person.branchId || '',
        approvalMin: person.approvalMin ?? 0,
        approvalMax: person.approvalMax ?? '',
      })
      setError('')
      setManualUrl(null)
    }
  }, [person])

  if (!person || !form) return null
  const isSelf = person.id === viewer.id
  const update = (key) => (event) => setForm((prev) => ({ ...prev, [key]: event.target.value }))

  const save = async (changes, message) => {
    setError('')
    setSaving(true)
    try {
      await updateUser.mutateAsync({ id: person.id, body: changes })
      notify(message)
      onClose()
    } catch (saveError) {
      setError(saveError.message)
    } finally {
      setSaving(false)
    }
  }

  const handleSubmit = (event) => {
    event.preventDefault()
    save(
      {
        name: form.name,
        phone: form.phone,
        role: form.role,
        managerId: takesManager(form.role) ? form.managerId || null : null,
        ...(takesPartner(form.role) ? { partnerId: form.partnerId || null } : {}),
        ...(takesBranch(form.role) ? { branchId: form.branchId || null } : {}),
        approvalMin: form.approvalMin,
        approvalMax: form.approvalMax,
      },
      'Changes saved'
    )
  }

  const remove = async () => {
    setError('')
    setSaving(true)
    try {
      await deleteUser.mutateAsync(person.id)
      notify(`${person.name}’s account has been deleted`)
      onClose()
    } catch (deleteError) {
      setError(deleteError.message)
      setConfirmingDelete(false)
    } finally {
      setSaving(false)
    }
  }

  const sendLink = async () => {
    setError('')
    setSendingLink(true)
    try {
      const result = await sendPasswordLink.mutateAsync(person.id)
      if (result.emailed) {
        notify(result.purpose === 'invite' ? 'Invitation sent again' : 'Password reset link sent')
      } else if (result.inviteUrl) {
        setManualUrl(result.inviteUrl)
      } else {
        // Reset links only ever go to the person's own mailbox, so there is nothing to copy.
        setError('The reset link couldn’t be emailed. Check the email settings, or ask them to use “Forgot password” once email works.')
      }
    } catch (linkError) {
      setError(linkError.message)
    } finally {
      setSendingLink(false)
    }
  }

  const managerChoices = managers.filter((manager) => manager.id !== person.id)

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{person.name}</DialogTitle>
          <DialogDescription>{person.email}</DialogDescription>
        </DialogHeader>
        <form onSubmit={handleSubmit} className="space-y-4" noValidate>
          <Field id="edit-name" label="Full name">
            <Input autoCapitalize="words" id="edit-name" value={form.name} onChange={update('name')} />
          </Field>
          <Field id="edit-role" label="Role" hint={isSelf ? 'You can’t change your own role.' : roleDescription(form.role)}>
            <Select id="edit-role" value={form.role} onChange={update('role')} disabled={isSelf}>
              {staffRoleKeys().map((value) => (
                <option key={value} value={value}>
                  {roleLabel(value)}
                </option>
              ))}
            </Select>
          </Field>
          {takesManager(form.role) ? (
            <Field id="edit-manager" label="Reports to">
              <Select id="edit-manager" value={form.managerId} onChange={update('managerId')}>
                <option value="">No relationship manager</option>
                {managerChoices.map((manager) => (
                  <option key={manager.id} value={manager.id}>
                    {manager.name}
                  </option>
                ))}
              </Select>
            </Field>
          ) : null}
          {takesPartner(form.role) ? <PartnerField id="edit-partner" value={form.partnerId} partners={partners} onChange={update('partnerId')} /> : null}
          {/* Only an administrator moves their own branch (the server refuses it too). */}
          {takesBranch(form.role) ? <BranchField id="edit-branch" value={form.branchId} branches={branches} onChange={update('branchId')} disabled={isSelf && viewer.role !== 'admin'} /> : null}
          <Field id="edit-phone" label="Phone">
            <Input id="edit-phone" type="tel" value={form.phone} onChange={update('phone')} />
          </Field>
          {hasApprovalBand(form.role) ? (
            <div className="grid gap-4 sm:grid-cols-2">
              <Field id="edit-approval-min" label="Minimum approval amount (K)" hint="Applications outside this band cannot be assigned to this person or approved by them.">
                <Input id="edit-approval-min" type="number" min="0" step="1" value={form.approvalMin} onChange={update('approvalMin')} />
              </Field>
              <Field id="edit-approval-max" label="Maximum approval amount (K)" hint="Leave blank for no upper limit.">
                <Input id="edit-approval-max" type="number" min="0" step="1" value={form.approvalMax} onChange={update('approvalMax')} />
              </Field>
            </div>
          ) : null}

          {manualUrl ? <ManualLink url={manualUrl} /> : null}
          <FormError message={error} />

          <div className="flex flex-wrap items-center gap-2 border-t pt-4">
            {person.status !== 'disabled' ? (
              <Button type="button" variant="outline" size="sm" onClick={sendLink} disabled={sendingLink}>
                {sendingLink ? <Loader2 className="animate-spin" /> : <Mail />}
                {person.status === 'invited' ? 'Resend invitation' : 'Send password reset'}
              </Button>
            ) : null}
            {!isSelf && person.twoFactorEnabled ? (
              <Button type="button" variant="outline" size="sm" disabled={saving} onClick={() => save({ resetTwoFactor: true }, `${person.name} can set up two-step sign-in again`)}>
                Reset two-step sign-in
              </Button>
            ) : null}
            {!isSelf ? (
              person.status === 'disabled' ? (
                <Button type="button" variant="outline" size="sm" disabled={saving} onClick={() => save({ status: 'active' }, `${person.name} can sign in again`)}>
                  Enable account
                </Button>
              ) : (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                  disabled={saving}
                  onClick={() => save({ status: 'disabled' }, `${person.name} has been signed out and can no longer sign in`)}
                >
                  Disable account
                </Button>
              )
            ) : null}
            {!isSelf && !confirmingDelete ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                disabled={saving}
                onClick={() => setConfirmingDelete(true)}
              >
                <Trash2 />
                Delete account
              </Button>
            ) : null}
          </div>

          {confirmingDelete ? (
            <div role="alertdialog" aria-labelledby="delete-title" className="rounded-md border border-destructive/40 bg-destructive/5 p-4 text-sm">
              <p id="delete-title" className="font-semibold text-foreground">
                Delete {person.name}’s account?
              </p>
              <p className="mt-1 text-muted-foreground">
                They’re signed out and can never sign in again, and their email, phone and password are erased (the email can be invited again). Cases and decisions they were part of keep their name, so the records still say who did what. This can’t be undone.
              </p>
              <div className="mt-3 flex justify-end gap-2">
                <Button type="button" variant="outline" size="sm" onClick={() => setConfirmingDelete(false)} disabled={saving}>
                  Keep the account
                </Button>
                <Button type="button" variant="destructive" size="sm" onClick={remove} disabled={saving}>
                  {saving ? <Loader2 className="animate-spin" /> : <Trash2 />}
                  Delete account
                </Button>
              </div>
            </div>
          ) : null}

          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={saving || form.name.trim().length < 2}>
              {saving ? <Loader2 className="animate-spin" /> : null}
              Save changes
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
