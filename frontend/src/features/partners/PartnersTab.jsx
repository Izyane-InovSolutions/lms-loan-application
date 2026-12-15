import React, { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ArrowLeft, ChevronRight, Download, Handshake, Plus, Search, Trash2, Users } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { cn } from '@/shared/lib/utils'
import { partnerActive } from '@/domain/partners'
import { buildProducts } from '@/domain/loanProducts'
import { StaffList, downloadTemplate } from './StaffList'
import { EmptyState, Field, FormError, Panel } from '@/shared/ui/workspace'
import { SaveBar, Toggle, useSettingGroup } from '@/features/settings'

const blankPartner = () => ({ id: '', name: '', mouReference: '', mouEndsOn: '', active: true, staffList: null, isNew: true })

const shortDate = (day) => new Date(`${day}T12:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })

/** Where a partner stands: taking applications, paused, its MoU ended, or not saved yet. */
const statusOf = (partner) => {
  if (partner.isNew || !partner.id) return { label: 'Not saved yet', tone: 'bg-primary/10 text-primary' }
  if (partnerActive(partner)) return { label: 'Taking applications', tone: 'bg-success/10 text-success' }
  if (!partner.mouEndsOn) return { label: 'No end date', tone: 'bg-warning/10 text-warning' }
  if (partner.mouEndsOn < new Date().toISOString().slice(0, 10)) return { label: 'MoU ended', tone: 'bg-muted text-muted-foreground' }
  return { label: 'Paused', tone: 'bg-muted text-muted-foreground' }
}

function StatusPill({ partner }) {
  const status = statusOf(partner)
  return <span className={cn('inline-block whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium', status.tone)}>{status.label}</span>
}

/**
 * Settings → Partners: the MoU partners whose employees get pre-approved loans
 * (src/domain/partners.js), as a table; a partner opens on its own view (?partner=<id>),
 * to edit it and see its staff list. A loan product is made pre-approved for one of them
 * on the Loan products tab; their own staff confirm applicants on the Partner requests page.
 */
export function PartnersTab({ settings, notify, onSaved }) {
  const group = useSettingGroup('partners', settings.partners, notify)
  const list = group.value.list || []
  const [params, setParams] = useSearchParams()
  const selected = params.get('partner')
  const index = selected ? list.findIndex((partner, at) => (partner.id || `new-${at}`) === selected) : -1
  const products = useMemo(() => Object.values(buildProducts(settings.products || {})).filter((product) => !product.deleted), [settings.products])

  const open = (key) => {
    const next = new URLSearchParams(params)
    if (key) next.set('partner', key)
    else next.delete('partner')
    setParams(next, { replace: !key })
  }
  const update = (at, changes) => group.set({ list: list.map((partner, i) => (i === at ? { ...partner, ...changes } : partner)) })
  const add = () => {
    group.set({ list: [...list, blankPartner()] })
    open(`new-${list.length}`)
  }
  const save = async () => {
    const saved = await group.save({ list: list.map(({ isNew: _isNew, ...partner }) => partner) })
    if (!saved) return
    onSaved()
    // A new partner gets its id on saving: stay on it under that id.
    if (selected?.startsWith('new-') && saved.list?.[index]?.id) open(saved.list[index].id)
  }
  const remove = (at) => {
    group.set({ list: list.filter((_, i) => i !== at) })
    open(null)
  }

  if (selected && index >= 0) {
    return (
      <PartnerDetail
        partner={list[index]}
        index={index}
        products={products.filter((product) => product.preApproval?.enabled && product.preApproval.partnerId === list[index].id)}
        group={group}
        notify={notify}
        onBack={() => open(null)}
        onChange={(changes) => update(index, changes)}
        onRemove={() => remove(index)}
        onSave={save}
        onUploaded={onSaved}
      />
    )
  }

  return <PartnersTable list={list} products={products} group={group} onOpen={open} onAdd={add} onSave={save} />
}

/** Every partner in one table: the MoU, its products, the staff list and where it stands. A row opens the partner. */
function PartnersTable({ list, products, group, onOpen, onAdd, onSave }) {
  const [query, setQuery] = useState('')
  const needle = query.trim().toLowerCase()
  const rows = list
    .map((partner, index) => ({ partner, key: partner.id || `new-${index}` }))
    .filter(({ partner }) => !needle || `${partner.name} ${partner.mouReference}`.toLowerCase().includes(needle))
  const taking = list.filter((partner) => partnerActive(partner)).length
  const productCount = (partner) => products.filter((product) => product.preApproval?.enabled && product.preApproval.partnerId === partner.id).length

  return (
    <div className="space-y-6">
      <Panel
        title="Partners"
        description="Organisations you have an MoU with. Their employees can apply for loan products pre-approved for them: the partner confirms each applicant works there, then a loan officer or sales manager issues the offer."
      >
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <p className="text-sm text-muted-foreground">
            {list.length} {list.length === 1 ? 'partner' : 'partners'} · {taking} taking applications
          </p>
          <div className="flex w-full flex-wrap gap-2 sm:w-auto">
            {list.length > 4 ? (
              <div className="relative min-w-0 flex-1 sm:w-64 sm:flex-none">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
                <Input aria-label="Find a partner" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Find a partner or MoU" className="h-9 pl-8" />
              </div>
            ) : null}
            <Button size="sm" onClick={onAdd}>
              <Plus />
              Add a partner
            </Button>
          </div>
        </div>

        {list.length ? (
          <div className="overflow-x-auto rounded-lg border">
            <table className="w-full min-w-[760px] text-sm">
              <caption className="sr-only">Partners</caption>
              <thead>
                <tr className="border-b bg-muted/40 text-left text-xs text-muted-foreground">
                  <th scope="col" className="px-4 py-2.5 font-medium">
                    Partner
                  </th>
                  <th scope="col" className="px-4 py-2.5 font-medium">
                    MoU reference
                  </th>
                  <th scope="col" className="px-4 py-2.5 font-medium">
                    MoU ends
                  </th>
                  <th scope="col" className="px-4 py-2.5 text-right font-medium">
                    Products
                  </th>
                  <th scope="col" className="px-4 py-2.5 text-right font-medium">
                    Staff list
                  </th>
                  <th scope="col" className="px-4 py-2.5 font-medium">
                    Status
                  </th>
                  <th scope="col" className="px-4 py-2.5">
                    <span className="sr-only">Open</span>
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {rows.map(({ partner, key }) => (
                  <tr key={key} className="group cursor-pointer transition-colors hover:bg-muted/30" onClick={() => onOpen(key)}>
                    <td className="px-4 py-3">
                      <span className="flex items-center gap-3">
                        <span className="grid size-8 shrink-0 place-items-center rounded-md bg-primary/10 text-primary">
                          <Handshake className="size-4" aria-hidden="true" />
                        </span>
                        <button
                          type="button"
                          onClick={(event) => {
                            event.stopPropagation()
                            onOpen(key)
                          }}
                          className="rounded text-left font-medium text-foreground group-hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                        >
                          {partner.name || 'New partner'}
                        </button>
                      </span>
                    </td>
                    <td className="px-4 py-3 text-muted-foreground">{partner.mouReference || '—'}</td>
                    <td className="whitespace-nowrap px-4 py-3 text-muted-foreground">{partner.mouEndsOn ? shortDate(partner.mouEndsOn) : '—'}</td>
                    <td className="px-4 py-3 text-right tabular-nums text-muted-foreground">{productCount(partner) || '—'}</td>
                    <td className="px-4 py-3 text-right tabular-nums text-muted-foreground">{partner.staffList?.count ? `${partner.staffList.count.toLocaleString()} people` : 'None'}</td>
                    <td className="px-4 py-3">
                      <StatusPill partner={partner} />
                    </td>
                    <td className="px-4 py-3 text-right">
                      <ChevronRight className="ml-auto size-4 text-muted-foreground group-hover:text-foreground" aria-hidden="true" />
                    </td>
                  </tr>
                ))}
                {!rows.length ? (
                  <tr>
                    <td colSpan={7} className="px-4 py-6 text-center text-sm text-muted-foreground">
                      No partner matches “{query}”.
                    </td>
                  </tr>
                ) : null}
              </tbody>
            </table>
          </div>
        ) : (
          <EmptyState icon={Users} title="No partners yet">
            Add the organisations you have an MoU with.
          </EmptyState>
        )}
        <FormError message={group.error} />
        {/* A partner removed from its own view is only gone once saved. */}
        {group.dirty ? <SaveBar dirty={group.dirty} saving={group.saving} onSave={onSave} /> : null}
      </Panel>
    </div>
  )
}

/** One partner: its details to edit, the loan products pre-approved for it, and its staff list. */
function PartnerDetail({ partner, index, products, group, notify, onBack, onChange, onRemove, onSave, onUploaded }) {
  const saved = Boolean(partner.id) && !partner.isNew
  return (
    <div className="space-y-6">
      <div className="min-w-0">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 rounded text-sm text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          All partners
        </button>
        <h2 className="mt-2 flex flex-wrap items-center gap-2 text-xl font-semibold text-foreground">
          {partner.name || 'New partner'}
          <StatusPill partner={partner} />
        </h2>
        {partner.mouReference ? <p className="text-sm text-muted-foreground">MoU {partner.mouReference}</p> : null}
      </div>

      <Panel title="Details" description="Applications go to this partner to confirm employment while it is taking applications and its MoU hasn’t ended.">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field id={`partner-name-${index}`} label="Partner">
            <Input id={`partner-name-${index}`} value={partner.name} onChange={(event) => onChange({ name: event.target.value })} placeholder="Zesco Limited" />
          </Field>
          <Field id={`partner-mou-${index}`} label="MoU reference">
            <Input id={`partner-mou-${index}`} value={partner.mouReference} onChange={(event) => onChange({ mouReference: event.target.value })} placeholder="MOU-2026-014" />
          </Field>
          <Field id={`partner-ends-${index}`} label="MoU ends on" hint="No new applications are sent to the partner after this day.">
            <Input id={`partner-ends-${index}`} type="date" value={partner.mouEndsOn} onChange={(event) => onChange({ mouEndsOn: event.target.value })} />
          </Field>
          <div className="flex items-end">
            <Toggle
              id={`partner-active-${index}`}
              label="Taking applications"
              description={partner.active !== false ? '' : 'Paused: applications go through the usual review.'}
              checked={partner.active !== false}
              onChange={(active) => onChange({ active })}
            />
          </div>
        </div>
        <div className="mt-5 border-t pt-4">
          <p className="text-sm font-medium text-foreground">Loan products</p>
          <p className="mt-1 text-sm text-muted-foreground">
            {products.length ? products.map((product) => product.name).join(', ') : 'None yet. Make a product pre-approved for this partner on the Loan products tab.'}
          </p>
        </div>
        <FormError message={group.error} />
        <SaveBar dirty={group.dirty} saving={group.saving} onSave={onSave}>
          <Button variant="ghost" size="sm" className="mr-auto text-destructive hover:text-destructive" onClick={onRemove}>
            <Trash2 />
            Remove partner
          </Button>
        </SaveBar>
      </Panel>

      {saved ? (
        <StaffList partner={partner} notify={notify} onUploaded={onUploaded} />
      ) : (
        <Panel title="Staff list" description="Save the partner first, then upload their staff list.">
          <Button variant="outline" size="sm" onClick={() => downloadTemplate(partner, notify)}>
            <Download />
            Download the template
          </Button>
        </Panel>
      )}
    </div>
  )
}
