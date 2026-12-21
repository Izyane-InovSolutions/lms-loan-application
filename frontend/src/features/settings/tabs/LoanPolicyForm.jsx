import React, { useState } from 'react'

import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { hasPermission } from '@/domain/roles'
import { CATEGORIES, TREATMENTS } from '@/domain/obligations'
import { POLICY_FIELDS, POLICY_PURPOSES, SECTION_LABELS } from '@/domain/loanPolicy'
import { Field, Panel } from '@/shared/ui/workspace'
import { Toggle } from '../components/settingsKit'

const textareaClass =
  'w-full rounded-md border border-input bg-background px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring'

/** Ticks for a list of keys; none ticked has a meaning of its own, which `none` says. */
function Ticks({ id, label, options, value, none, onChange }) {
  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium text-foreground">{label}</legend>
      <div className="flex flex-wrap gap-x-5 gap-y-2">
        {options.map(([key, name]) => (
          <label key={key} htmlFor={`${id}-${key}`} className="flex cursor-pointer items-center gap-2 text-sm text-foreground">
            <input id={`${id}-${key}`} type="checkbox" checked={value.includes(key)} onChange={(event) => onChange(event.target.checked ? [...value, key] : value.filter((entry) => entry !== key))} className="size-4 accent-primary" />
            {name}
          </label>
        ))}
      </div>
      {none && !value.length ? <p className="text-xs text-muted-foreground">None ticked: {none.charAt(0).toLowerCase() + none.slice(1)}.</p> : null}
    </fieldset>
  )
}

function PolicyField({ section, field, value, roles, onChange }) {
  const id = `policy-${section}-${field.key}`
  if (field.type === 'toggle') return <Toggle id={id} label={field.label} description={field.hint} checked={Boolean(value)} onChange={onChange} />
  if (field.type === 'files') return <Ticks id={id} label={field.label} options={field.options} value={value} onChange={onChange} />
  if (field.type === 'roles') return <Ticks id={id} label={field.label} options={rolesFor(roles, field.permission)} value={value} none={field.none} onChange={onChange} />
  const hint = [field.hint, field.optional ? `Leave empty for: ${field.none.charAt(0).toLowerCase() + field.none.slice(1)}.` : null].filter(Boolean).join(' ')
  return (
    <Field id={id} label={field.type === 'percent' ? `${field.label} (%)` : field.type === 'money' ? `${field.label} (ZMW)` : field.label} hint={hint || undefined}>
      {field.type === 'choice' ? (
        <Select id={id} value={value} onChange={(event) => onChange(event.target.value)}>
          {field.options.map(([key, name]) => (
            <option key={key} value={key}>
              {name}
            </option>
          ))}
        </Select>
      ) : (
        <Input id={id} type="text" inputMode={field.type === 'text' ? undefined : 'decimal'} autoComplete="off" value={value} onChange={(event) => onChange(event.target.value)} />
      )}
    </Field>
  )
}

const rolesFor = (roles, permission) => roles.filter((role) => role.key !== 'customer' && (!permission || hasPermission(role, permission))).map((role) => [role.key, role.label])

/** The rules, one fold per section. `form` is loanPolicy.js's formOf(); every change goes through `onChange(nextForm)`. */
export function LoanPolicyForm({ form, onChange, products, roles, notices }) {
  const [open, setOpen] = useState(['purposes'])
  const fold = (section) => ({
    title: SECTION_LABELS[section],
    collapsed: !open.includes(section),
    onToggle: () => setOpen((shown) => (shown.includes(section) ? shown.filter((entry) => entry !== section) : [...shown, section])),
  })
  const set = (section, key, value) => onChange({ ...form, [section]: { ...form[section], [key]: value } })
  const fieldsOf = (section) => (
    <div className="grid gap-5 sm:grid-cols-2">
      {POLICY_FIELDS[section].map((field) => (
        <div key={field.key} className={['toggle', 'roles', 'files'].includes(field.type) ? 'sm:col-span-2' : undefined}>
          <PolicyField section={section} field={field} value={form[section][field.key]} roles={roles} onChange={(value) => set(section, field.key, value)} />
        </div>
      ))}
    </div>
  )
  return (
    <div className="space-y-3">
      <Panel {...fold('purposes')} description="What an applicant can ask for, on which products, and who approves it.">
        <ul className="divide-y">
          {POLICY_PURPOSES.map(([key, label]) => (
            <li key={key} className="space-y-4 py-5 first:pt-0 last:pb-0">
              <Purpose id={key} label={label} entry={form.purposes[key]} products={products} roles={roles} onChange={(entry) => set('purposes', key, entry)} />
            </li>
          ))}
        </ul>
      </Panel>
      <Panel {...fold('buyouts')}>{fieldsOf('buyouts')}</Panel>
      <Panel {...fold('consolidation')}>{fieldsOf('consolidation')}</Panel>
      <Panel {...fold('affordability')}>{fieldsOf('affordability')}</Panel>
      <Panel {...fold('nonPerforming')} description="What an unpaid account on the credit report means for a case. None of these declines anybody by itself.">
        <div className="space-y-6">
          <Treatments form={form} products={products} onChange={(nonPerforming) => onChange({ ...form, nonPerforming })} />
          {fieldsOf('nonPerforming')}
        </div>
      </Panel>
      <Panel {...fold('clearanceLetters')}>{fieldsOf('clearanceLetters')}</Panel>
      <Panel {...fold('settlements')}>{fieldsOf('settlements')}</Panel>
      <p className="pt-3 text-sm text-muted-foreground">The next three sections apply to every case as soon as they are approved, also to cases already open.</p>
      <Panel {...fold('lms')}>{fieldsOf('lms')}</Panel>
      <Panel {...fold('notices')} description="What applicants are told. Each message names what can be filled in.">
        <ul className="divide-y">
          {Object.entries(notices).map(([key, { label, placeholders }]) => (
            <li key={key} className="space-y-3 py-5 first:pt-0 last:pb-0">
              <Notice id={key} label={label} placeholders={placeholders} entry={form.notices[key]} onChange={(entry) => set('notices', key, entry)} />
            </li>
          ))}
        </ul>
      </Panel>
      <Panel {...fold('reminders')}>{fieldsOf('reminders')}</Panel>
    </div>
  )
}

function Purpose({ id, label, entry, products, roles, onChange }) {
  const name = `policy-purpose-${id}`
  return (
    <>
      <Toggle id={name} label={label} checked={entry.enabled} onChange={(enabled) => onChange({ ...entry, enabled })} />
      {entry.enabled ? (
        <div className="space-y-4 border-l-2 pl-4">
          <Ticks id={`${name}-products`} label="Loan products" options={products.map((product) => [product.id, product.name])} value={entry.products} none="Every product" onChange={(value) => onChange({ ...entry, products: value })} />
          <Ticks id={`${name}-roles`} label="Who approves it" options={rolesFor(roles, 'cases.decide')} value={entry.approverRoles} none="Anyone who may approve loans" onChange={(value) => onChange({ ...entry, approverRoles: value })} />
          <Field id={`${name}-documents`} label="Supporting documents to ask for" hint="One per line, up to five.">
            <textarea id={`${name}-documents`} rows={2} className={textareaClass} value={entry.documents} onChange={(event) => onChange({ ...entry, documents: event.target.value })} />
          </Field>
        </div>
      ) : null}
    </>
  )
}

/** What each kind of reported account means, for every product and for the ones with rules of their own. */
function Treatments({ form, products, onChange }) {
  const [picked, setPicked] = useState('')
  const rules = form.nonPerforming
  const own = Object.keys(rules.products)
  const others = products.filter((product) => !own.includes(product.id))
  const setOwn = (id, values) => onChange({ ...rules, products: { ...rules.products, [id]: values } })
  return (
    <div className="space-y-5">
      <TreatmentRow id="every" title="Every product" values={rules.treatment} onChange={(treatment) => onChange({ ...rules, treatment })} />
      {own.map((id) => (
        <div key={id} className="space-y-3 border-t pt-5">
          <TreatmentRow id={id} title={products.find((product) => product.id === id)?.name || id} values={rules.products[id]} inherit onChange={(values) => setOwn(id, values)} />
          <Button type="button" size="sm" variant="outline" onClick={() => onChange({ ...rules, products: Object.fromEntries(Object.entries(rules.products).filter(([key]) => key !== id)) })}>
            Use the rules for every product
          </Button>
        </div>
      ))}
      {others.length ? (
        <div className="flex flex-wrap items-end gap-3 border-t pt-5">
          <div className="w-64">
            <Field id="policy-treatment-add" label="Give a product its own rules">
              <Select id="policy-treatment-add" value={picked} onChange={(event) => setPicked(event.target.value)}>
                <option value="">Choose a product…</option>
                {others.map((product) => (
                  <option key={product.id} value={product.id}>
                    {product.name}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
          <Button
            type="button"
            variant="outline"
            disabled={!picked}
            onClick={() => {
              setOwn(picked, { ...rules.treatment })
              setPicked('')
            }}
          >
            Add
          </Button>
        </div>
      ) : null}
    </div>
  )
}

function TreatmentRow({ id, title, values, inherit = false, onChange }) {
  return (
    <fieldset className="space-y-3">
      <legend className="text-sm font-semibold text-foreground">{title}</legend>
      <div className="grid gap-4 sm:grid-cols-2">
        {Object.entries(CATEGORIES).map(([category, label]) => {
          const field = `policy-treatment-${id}-${category}`
          return (
            <Field key={category} id={field} label={label}>
              <Select
                id={field}
                value={values[category] || ''}
                onChange={(event) => {
                  const next = { ...values, [category]: event.target.value }
                  if (!event.target.value) delete next[category]
                  onChange(next)
                }}
              >
                {inherit ? <option value="">As for every product</option> : null}
                {Object.entries(TREATMENTS).map(([key, words]) => (
                  <option key={key} value={key}>
                    {words}
                  </option>
                ))}
              </Select>
            </Field>
          )
        })}
      </div>
    </fieldset>
  )
}

function Notice({ id, label, placeholders, entry, onChange }) {
  const name = `policy-notice-${id}`
  return (
    <>
      <Toggle id={name} label={label} checked={entry.enabled} onChange={(enabled) => onChange({ ...entry, enabled })} />
      {entry.enabled ? (
        <div className="space-y-3">
          <Field id={`${name}-headline`} label="Headline">
            <Input id={`${name}-headline`} maxLength={120} value={entry.headline} onChange={(event) => onChange({ ...entry, headline: event.target.value })} />
          </Field>
          <Field id={`${name}-body`} label="Message" hint={`Filled in for you: ${placeholders.map((word) => `{${word}}`).join(', ')}.`}>
            <textarea id={`${name}-body`} rows={3} maxLength={800} className={textareaClass} value={entry.body} onChange={(event) => onChange({ ...entry, body: event.target.value })} />
          </Field>
        </div>
      ) : null}
    </>
  )
}
