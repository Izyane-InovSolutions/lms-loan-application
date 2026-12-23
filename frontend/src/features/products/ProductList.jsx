import React, { useEffect, useState } from 'react'
import { Loader2, Plus, Trash2 } from 'lucide-react'
import { MouBadge, isMouProduct } from '@/shared/ui/MouBadge'
import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/shared/ui/dialog'
import { cn } from '@/shared/lib/utils'
import { APPLICANT_FORMS, OTHER_PURPOSE, PRODUCT_ID_PATTERN, productDefaults, purposeOf, subcategoryOf } from '@/domain/loanProducts'
import { describeRequirement } from '@/domain/collateral'
import { Field, FormError } from '@/shared/ui/workspace'
import { PurposeField, ProductEditor } from './ProductEditor.jsx'
import { slugOf } from './lib.js'
import { useDeleteProduct, useSaveProduct } from './api.js'

export function Products({ products, takenIds, loanTypes, types, partners = [], onSaved, notify }) {
  const [selectedId, setSelectedId] = useState(products[0]?.id)
  const [adding, setAdding] = useState(false)
  const selected = products.find((product) => product.id === selectedId) || products[0]

  const saveProduct = useSaveProduct()
  const deleteProduct = useDeleteProduct()

  const save = async (product) => {
    const response = await saveProduct.mutateAsync(product)
    onSaved(response.products)
    notify('Product saved')
    return response.products
  }

  const remove = async (product) => {
    const response = await deleteProduct.mutateAsync(product)
    onSaved(response.products)
    setSelectedId(null)
    notify(
      response.kept
        ? `${product.name} deleted. ${response.applications} ${response.applications === 1 ? 'application was' : 'applications were'} made under it, so it is kept for ${response.applications === 1 ? 'that one' : 'them'} only.`
        : `${product.name} deleted`
    )
  }

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[260px_minmax(0,1fr)]">
      <div className="space-y-2">
        {loanTypes.map((loanType) => (
          <div key={loanType.key} className="space-y-1">
            <p className="px-3 pt-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">{loanType.label}</p>
            {loanType.subcategories.map((sub) => (
              <div key={sub.key} className="space-y-1">
                <p className="px-3 pt-1 text-xs font-medium text-muted-foreground">{sub.label}</p>
                <ul className="space-y-1">
                  {products
                    .filter((product) => product.loanType === loanType.key && subcategoryOf(product, loanTypes)?.key === sub.key)
                    .map((product) => (
                      <li key={product.id}>
                        <button
                          type="button"
                          onClick={() => setSelectedId(product.id)}
                          className={cn(
                            'flex w-full items-start gap-2 rounded-md px-3 py-2 text-left text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                            selected?.id === product.id ? 'bg-card shadow-sm ring-1 ring-border' : 'hover:bg-card/60'
                          )}
                        >
                          <span className="min-w-0 flex-1">
                            <span className="flex min-w-0 items-center gap-1.5">
                              <span className="truncate font-medium text-foreground">{product.name}</span>
                              {isMouProduct(product) ? <MouBadge /> : null}
                            </span>
                            <span className="block text-xs text-muted-foreground">
                              {purposeOf(product)?.label || 'General purpose'} · {product.documents.length} documents
                              {product.collateral.requirement !== 'none' ? ` · collateral ${describeRequirement(product).toLowerCase()}` : ''}
                            </span>
                          </span>
                          <span className={cn('mt-0.5 shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium', product.enabled ? 'bg-success/15 text-success' : 'bg-muted text-muted-foreground')}>
                            {product.enabled ? 'Offered' : 'Off'}
                          </span>
                        </button>
                      </li>
                    ))}
                </ul>
              </div>
            ))}
          </div>
        ))}
        <Button variant="outline" size="sm" className="w-full" onClick={() => setAdding(true)}>
          <Plus />
          Add a product
        </Button>
      </div>

      {selected ? <ProductEditor key={selected.id} product={selected} loanTypes={loanTypes} types={types} partners={partners} onSave={save} onDelete={remove} /> : null}

      <AddProductDialog
        loanTypes={loanTypes}
        open={adding}
        onOpenChange={setAdding}
        taken={takenIds}
        onCreate={async (draft) => {
          await save(draft)
          setSelectedId(draft.id)
        }}
      />
    </div>
  )
}

export function AddProductDialog({ loanTypes, open, onOpenChange, taken, onCreate }) {
  const [name, setName] = useState('')
  const [id, setId] = useState('')
  const [idEdited, setIdEdited] = useState(false)
  const [loanTypeKey, setLoanTypeKey] = useState(loanTypes[0]?.key)
  const loanType = loanTypes.find((type) => type.key === loanTypeKey) || loanTypes[0]
  const form = loanType?.form || 'personal'
  const [purpose, setPurpose] = useState('')
  const [customPurpose, setCustomPurpose] = useState('')
  const [subcategory, setSubcategory] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (open) {
      setName('')
      setId('')
      setIdEdited(false)
      setLoanTypeKey(loanTypes[0]?.key)
      setPurpose('')
      setCustomPurpose('')
      setSubcategory('')
      setError('')
      setBusy(false)
    }
  }, [open, loanTypes])

  const problem = !name.trim()
    ? 'Give the product a name.'
    : !PRODUCT_ID_PATTERN.test(id)
      ? 'The id needs at least 2 characters: lower-case letters, numbers and dashes, starting with a letter.'
      : taken.includes(id)
        ? 'Another product already uses this id.'
        : null

  const create = async (event) => {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      // Off until the admin has checked its pricing, documents and collateral.
      await onCreate({
        ...productDefaults(form),
        id,
        name: name.trim(),
        loanType: loanType.key,
        subcategory: subcategory || loanType.subcategories[0]?.key || null,
        purpose: purpose || null,
        customPurpose: purpose === OTHER_PURPOSE ? customPurpose.trim() : '',
        enabled: false,
      })
      onOpenChange(false)
    } catch (createError) {
      setError(createError.message)
      setBusy(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Add a loan product</DialogTitle>
          <DialogDescription>It starts switched off, with its form’s usual pricing and documents. Adjust them, then switch it on.</DialogDescription>
        </DialogHeader>
        <form onSubmit={create} className="space-y-4" noValidate>
          <Field id="new-product-name" label="Name" hint="As applicants see it, e.g. Civil Servant Loan.">
            <Input
              id="new-product-name"
              value={name}
              onChange={(event) => {
                setName(event.target.value)
                if (!idEdited) setId(slugOf(event.target.value))
              }}
            />
          </Field>
          <Field id="new-product-id" label="Id" hint="Appears in the application link (/apply/your-id). It can’t be changed later.">
            <Input
              id="new-product-id"
              data-preserve-case=""
              value={id}
              onChange={(event) => {
                setIdEdited(true)
                setId(slugOf(event.target.value))
              }}
            />
          </Field>
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium text-foreground">Loan category</legend>
            <div className="grid gap-2 sm:grid-cols-2">
              {loanTypes.map((type) => (
                <label
                  key={type.key}
                  className={cn('flex cursor-pointer flex-col rounded-lg border p-3 text-sm', loanType?.key === type.key ? 'border-primary bg-primary/5 ring-1 ring-primary' : 'hover:bg-muted/40')}
                >
                  <input
                    type="radio"
                    name="new-product-type"
                    value={type.key}
                    checked={loanType?.key === type.key}
                    onChange={() => {
                      setLoanTypeKey(type.key)
                      // A listed purpose belongs to its form; the admin's own wording fits any.
                      if (purpose !== OTHER_PURPOSE) setPurpose('')
                      setSubcategory('')
                    }}
                    className="sr-only"
                  />
                  <span className="font-medium text-foreground">{type.label}</span>
                  <span className="mt-0.5 text-xs text-muted-foreground">{APPLICANT_FORMS[type.form].label} application form</span>
                </label>
              ))}
            </div>
            <p className="text-xs text-muted-foreground">Its category’s form decides the questions asked and which credit rules apply.</p>
          </fieldset>
          <Field id="new-product-subcategory" label="Sub category">
            <Select id="new-product-subcategory" value={subcategory || loanType?.subcategories[0]?.key || ''} onChange={(event) => setSubcategory(event.target.value)}>
              {(loanType?.subcategories || []).map((entry) => (
                <option key={entry.key} value={entry.key}>
                  {entry.label}
                </option>
              ))}
            </Select>
          </Field>
          <PurposeField
            id="new-product-purpose"
            form={form}
            purpose={purpose}
            customPurpose={customPurpose}
            hint="Shown to applicants with the product. Change it any time."
            onChange={(changes) => {
              if ('purpose' in changes) setPurpose(changes.purpose || '')
              if ('customPurpose' in changes) setCustomPurpose(changes.customPurpose)
            }}
          />
          <FormError message={error} />
          {problem && (name || id) ? <p className="text-sm text-muted-foreground">{problem}</p> : null}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy || Boolean(problem)}>
              {busy ? <Loader2 className="animate-spin" /> : null}
              Add product
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** Confirms deleting a product; says why if it can't be (the last one switched on). */
export function DeleteProductDialog({ product, open, onOpenChange, onDelete }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    if (open) {
      setBusy(false)
      setError('')
    }
  }, [open])
  const confirm = async () => {
    setBusy(true)
    setError('')
    try {
      await onDelete(product)
      onOpenChange(false)
    } catch (deleteError) {
      setError(deleteError.message)
      setBusy(false)
    }
  }
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Delete {product.name}?</DialogTitle>
          <DialogDescription>
            It disappears from the website and from this list, and can’t be brought back. If applications were made under it, it is kept for them only, so their documents, pricing and name still show.
          </DialogDescription>
        </DialogHeader>
        <FormError message={error} />
        <DialogFooter>
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>
            Cancel
          </Button>
          <Button type="button" variant="destructive" onClick={confirm} disabled={busy}>
            {busy ? <Loader2 className="animate-spin" /> : <Trash2 />}
            Delete product
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
