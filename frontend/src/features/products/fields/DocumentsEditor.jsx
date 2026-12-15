import React, { useState } from 'react'
import { ArrowDown, ArrowUp, FileText, Plus, Trash2 } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { DOCUMENT_CATALOGUE } from '@/domain/loanProducts'
import { Field } from '@/shared/ui/workspace'
import { slugOf } from '../lib.js'

export const CUSTOM = '__custom__'

export function DocumentsEditor({ product, onChange }) {
  const documents = product.documents
  const catalogue = DOCUMENT_CATALOGUE[product.form]
  const unused = catalogue.filter((entry) => !documents.some((document) => document.slot === entry.slot))
  const [adding, setAdding] = useState('')
  const [customName, setCustomName] = useState('')

  const update = (index, changes) => onChange(documents.map((document, position) => (position === index ? { ...document, ...changes } : document)))
  const move = (index, by) => {
    const next = [...documents]
    const [item] = next.splice(index, 1)
    next.splice(index + by, 0, item)
    onChange(next)
  }
  const customSlot = `custom.${slugOf(customName)}`
  const customTaken = documents.some((document) => document.slot === customSlot)

  const add = () => {
    if (adding === CUSTOM) {
      onChange([
        ...documents,
        {
          slot: customSlot,
          label: customName.trim(),
          docType: 'custom',
          description: '',
          required: true,
        },
      ])
      setCustomName('')
    } else {
      const entry = catalogue.find((item) => item.slot === adding)
      onChange([
        ...documents,
        {
          slot: entry.slot,
          label: entry.label,
          docType: entry.docType,
          description: entry.description || '',
          required: true,
        },
      ])
    }
    setAdding('')
  }

  return (
    <div className="space-y-4">
      {documents.length ? (
        <ul className="divide-y rounded-lg border">
          {documents.map((document, index) => {
            const known = catalogue.find((entry) => entry.slot === document.slot)
            return (
              <li key={document.slot} className="space-y-2 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <FileText className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  <Input aria-label="Document name" value={document.label} onChange={(event) => update(index, { label: event.target.value })} className="h-9 min-w-[12rem] flex-1 text-sm" />
                  <label className="flex items-center gap-2 text-sm">
                    <input type="checkbox" checked={document.required} onChange={(event) => update(index, { required: event.target.checked })} className="size-4 accent-primary" />
                    Required
                  </label>
                  <div className="flex items-center">
                    <Button type="button" variant="ghost" size="icon" className="size-8" disabled={index === 0} onClick={() => move(index, -1)} aria-label={`Move ${document.label} up`}>
                      <ArrowUp className="size-4" />
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="size-8"
                      disabled={index === documents.length - 1}
                      onClick={() => move(index, 1)}
                      aria-label={`Move ${document.label} down`}
                    >
                      <ArrowDown className="size-4" />
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="size-8 text-destructive"
                      onClick={() => onChange(documents.filter((_, position) => position !== index))}
                      aria-label={`Remove ${document.label}`}
                    >
                      <Trash2 className="size-4" />
                    </Button>
                  </div>
                </div>
                <Input
                  aria-label={`What ${document.label} is`}
                  placeholder={known ? 'Hint for applicants (optional)' : 'What it is, for applicants and the AI check, e.g. “A letter from your employer confirming your post.”'}
                  value={document.description}
                  onChange={(event) => update(index, { description: event.target.value })}
                  className="h-9 text-sm"
                />
                <p className="text-xs text-muted-foreground">{known ? `Checked by the AI as: ${known.label}` : 'Your own document: the AI checks it matches the name and description.'}</p>
              </li>
            )
          })}
        </ul>
      ) : (
        <p className="text-sm text-muted-foreground">No documents: applicants upload nothing for this product.</p>
      )}
      <div className="flex flex-wrap items-end gap-2">
        <Field id={`${product.id}-add-document`} label="Add a document">
          <Select id={`${product.id}-add-document`} value={adding} onChange={(event) => setAdding(event.target.value)} className="h-9 min-w-[16rem] text-sm">
            <option value="">Choose…</option>
            {unused.map((entry) => (
              <option key={entry.slot} value={entry.slot}>
                {entry.label}
              </option>
            ))}
            <option value={CUSTOM}>A document of your own…</option>
          </Select>
        </Field>
        {adding === CUSTOM ? (
          <Input
            aria-label="Name of your document"
            placeholder="e.g. Employer confirmation letter"
            value={customName}
            onChange={(event) => setCustomName(event.target.value)}
            className="h-9 w-64 text-sm"
          />
        ) : null}
        <Button type="button" variant="outline" size="sm" onClick={add} disabled={!adding || (adding === CUSTOM && (customName.trim().length < 3 || customTaken))}>
          <Plus />
          Add
        </Button>
      </div>
      {adding === CUSTOM && customTaken ? <p className="text-xs text-destructive">This product already has a document with that name.</p> : null}
      {product.form === 'business' ? <p className="text-xs text-muted-foreground">Each director’s NRC and passport photo are always asked for on the company form.</p> : null}
    </div>
  )
}
