import React from 'react'
import { Link } from 'react-router-dom'
import { Monitor, Smartphone, Tablet, Terminal } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { roleLabel } from '@/domain/roles'
import { statusLabel } from '@/domain/applications'
import { dateTime } from '@/shared/ui/workspace'
import { describeUserAgent } from '../lib/userAgent.js'
import { FIELD_LABELS, formatValue, humanize, plural, settingLabel } from '../lib/describeAction.js'

// Detail keys in plain words; others are shown with their name in words. Already in the
// one-line description, or only for machines, are left out.
const DETAIL_LABELS = {
  email: 'Email',
  role: 'Role',
  emailed: 'Email sent',
  reference: 'Case',
  status: 'Status after',
  fromStage: 'From stage',
  toStage: 'To stage',
  verdict: 'Verdict',
  partnerName: 'Partner',
  count: 'People on the list',
  skipped: 'Rows skipped',
  version: 'Version',
  fromVersion: 'Restored from version',
  moved: 'Cases moved',
  kept: 'Cases kept on their version',
  found: 'On the list',
  shown: 'Shown',
  total: 'Total',
  page: 'Page',
  searched: 'Searched',
  filename: 'File',
  document: 'Document',
  label: 'Name',
  kind: 'Kind',
  note: 'Note',
  target: 'Item',
  key: 'Check',
  states: 'States',
  policies: 'Policies',
  applications: 'Applications',
}
const HIDDEN_DETAIL = new Set(['before', 'after', 'actionLabel', 'partner', 'userAgent', 'id', 'signature', 'latitude', 'longitude'])

const wordsFor = (key) => DETAIL_LABELS[key] || humanize(key.replace(/([a-z])([A-Z])/g, '$1_$2').toLowerCase())

const detailValue = (key, value) => {
  if (key === 'role') return roleLabel(value)
  if (key === 'status' && typeof value === 'string') return statusLabel(value)
  if (key === 'emailed' && value === false) return 'No — link shared manually'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (typeof value === 'number') return value.toLocaleString()
  if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T/.test(value)) return dateTime(value)
  if (Array.isArray(value)) return value.length > 6 ? `${value.slice(0, 6).join(', ')} and ${value.length - 6} more` : value.join(', ') || 'none'
  if (value && typeof value === 'object') return Object.entries(value).map(([inner, innerValue]) => `${wordsFor(inner)}: ${typeof innerValue === 'object' ? JSON.stringify(innerValue) : innerValue}`).join(' · ')
  return String(value)
}

/** What a settings change changed: each top-level field whose value differs, before and after. */
const settingChanges = (before = {}, after = {}) =>
  [...new Set([...Object.keys(before || {}), ...Object.keys(after || {})])]
    .filter((key) => JSON.stringify(before?.[key]) !== JSON.stringify(after?.[key]))
    .map((key) => ({ key, before: before?.[key], after: after?.[key] }))

const shortValue = (value) => {
  if (value === null || value === undefined || value === '') return 'none'
  if (typeof value === 'boolean') return value ? 'on' : 'off'
  if (typeof value === 'object') return Array.isArray(value) ? plural(value.length, 'item') : 'changed'
  const text = String(value)
  return text.length > 60 ? `${text.slice(0, 57)}…` : text
}

const ENTITY_LABELS = { user: 'Account', application: 'Case', partner: 'Partner', setting: 'Setting', role: 'Role', workflow: 'Workflow', ruleset: 'Policy rules' }

/** Where the record lives in the workspace, when it has a page. */
const recordLink = (entry) => {
  if (entry.entityType === 'application' && entry.entityId) return { to: `/admin/applications/${entry.entityId}`, label: 'Open the case' }
  if (entry.entityType === 'partner' && entry.entityId) return { to: `/admin/settings?tab=partners&partner=${encodeURIComponent(entry.entityId)}`, label: 'Open the partner' }
  if (entry.entityType === 'setting' && entry.entityId) return { to: `/admin/settings?tab=${encodeURIComponent(entry.entityId)}`, label: 'Open these settings' }
  if (entry.action.startsWith('workflow.')) return { to: '/admin/workflow', label: 'Open the workflow' }
  if (entry.action.startsWith('rules.')) return { to: '/admin/rules', label: 'Open the policy rules' }
  return null
}

function DeviceIcon({ device }) {
  const Icon = device === 'Phone' ? Smartphone : device === 'Tablet' ? Tablet : device === 'Script or tool' ? Terminal : Monitor
  return <Icon className="size-3.5" aria-hidden="true" />
}

export function EntryDetail({ entry, onFilter }) {
  const { before, after, ...rest } = entry.detail || {}
  const isSetting = entry.action === 'settings.updated'
  const changes = isSetting ? settingChanges(before, after) : []
  const extra = Object.entries(rest).filter(([key, value]) => !HIDDEN_DETAIL.has(key) && value !== null && value !== undefined && value !== '')
  const link = recordLink(entry)
  return (
    <div className="space-y-3 bg-muted/30 px-5 py-4 text-sm sm:pl-[12.25rem]">
      {after && !isSetting ? (
        <dl className="space-y-1">
          {Object.keys(after).map((key) => (
            <div key={key} className="flex flex-wrap gap-x-2">
              <dt className="text-muted-foreground">{FIELD_LABELS[key] || wordsFor(key)}</dt>
              <dd className="text-foreground">
                {formatValue(key, before?.[key])} <span className="text-muted-foreground">to</span> {formatValue(key, after[key])}
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
      {isSetting ? (
        changes.length ? (
          <div>
            <p className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">What changed</p>
            <dl className="space-y-1">
              {changes.map((change) => (
                <div key={change.key} className="flex flex-wrap gap-x-2">
                  <dt className="text-muted-foreground">{wordsFor(change.key)}</dt>
                  <dd className="text-foreground">
                    {typeof change.after === 'object' && change.after !== null && !Array.isArray(change.after) ? (
                      'changed'
                    ) : (
                      <>
                        {shortValue(change.before)} <span className="text-muted-foreground">to</span> {shortValue(change.after)}
                      </>
                    )}
                  </dd>
                </div>
              ))}
            </dl>
          </div>
        ) : (
          <p className="text-muted-foreground">Saved with no changes.</p>
        )
      ) : null}
      {extra.length ? (
        <dl className="grid gap-x-8 gap-y-1 sm:grid-cols-2">
          {extra.map(([key, value]) => (
            <div key={key} className="flex min-w-0 gap-2">
              <dt className="shrink-0 text-muted-foreground">{wordsFor(key)}</dt>
              <dd className="min-w-0 break-words text-foreground">{detailValue(key, value)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-muted-foreground">
        {/* A case is named by its reference above; its internal id adds nothing. */}
        {entry.entityType && !(entry.entityType === 'application' && rest.reference) ? (
          <span>
            {ENTITY_LABELS[entry.entityType] || humanize(entry.entityType)} {entry.entityType === 'setting' ? settingLabel(entry.entityId) : entry.entityId}
          </span>
        ) : null}
        {entry.ip ? <span>From {entry.ip}</span> : null}
        {entry.userAgent ? (
          <span title={entry.userAgent} className="inline-flex items-center gap-1">
            <DeviceIcon device={describeUserAgent(entry.userAgent)?.device} />
            {describeUserAgent(entry.userAgent)?.label}
          </span>
        ) : null}
        <span className="font-mono">{entry.action}</span>
      </div>
      <div className="flex flex-wrap gap-2">
        {link ? (
          <Button asChild variant="outline" size="sm">
            <Link to={link.to}>{link.label}</Link>
          </Button>
        ) : null}
        {entry.actorId ? (
          <Button variant="ghost" size="sm" onClick={() => onFilter('actor', entry.actorId)}>
            Everything by {entry.actorLabel}
          </Button>
        ) : null}
        {entry.entityType && entry.entityId ? (
          <Button variant="ghost" size="sm" onClick={() => onFilter('entity', `${entry.entityType}:${entry.entityId}`)}>
            Everything on this {(ENTITY_LABELS[entry.entityType] || entry.entityType).toLowerCase()}
          </Button>
        ) : null}
      </div>
    </div>
  )
}
