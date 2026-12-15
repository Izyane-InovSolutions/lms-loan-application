import React, { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowLeft, Loader2 } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { Select } from '@/shared/ui/select'
import { cn } from '@/shared/lib/utils'
import { FormError, Panel } from '@/shared/ui/workspace'
import { sectionsFor } from './fields'
import { useProductCatalog } from '@/shared/hooks/useProducts'

export function BackLink() {
  return (
    <Link to="/admin/applications" className="inline-flex items-center gap-1.5 text-sm font-medium text-muted-foreground hover:text-foreground">
      <ArrowLeft className="size-4" aria-hidden="true" />
      Applications
    </Link>
  )
}

export function Fact({ label, value }) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-sm font-medium tabular-nums text-foreground">{value}</dd>
    </div>
  )
}

/**
 * The applicant's answers, then `cards` (more half-width panels) and `wide` (one
 * full-width panel). Cards in a row share its height; an odd last card spans the row.
 */
export function Details({ application, collateralCatalog, cards = [], wide = null }) {
  const sections = useMemo(() => sectionsFor(application, collateralCatalog).filter((section) => section.rows.some(([, value]) => value)), [application, collateralCatalog])
  const all = [
    ...sections.map((section) => (
      <Panel key={section.title} title={section.title}>
        <dl className="space-y-2.5">
          {section.rows
            .filter(([, value]) => value)
            .map(([label, value]) => (
              <div key={label} className="grid grid-cols-[9rem_1fr] gap-3 text-sm">
                <dt className="text-muted-foreground">{label}</dt>
                <dd className="text-foreground [overflow-wrap:anywhere]">{value}</dd>
              </div>
            ))}
        </dl>
      </Panel>
    )),
    ...cards,
  ]
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      {all.map((card, index) => (
        <div key={card.key} className={cn('[&>section]:h-full', all.length % 2 === 1 && index === all.length - 1 && 'lg:col-span-2')}>
          {card}
        </div>
      ))}
      {wide ? <div className="lg:col-span-2">{wide}</div> : null}
    </div>
  )
}

/** The case's branch, and for administrators a way to move it to another (or to none). */
export function BranchPanel({ application, canMove, onMove }) {
  const { branches } = useProductCatalog()
  const [target, setTarget] = useState('')
  const [moving, setMoving] = useState(false)
  const [error, setError] = useState('')
  const current = application.branchId || ''
  const move = async () => {
    setMoving(true)
    setError('')
    try {
      await onMove(target === '__none' ? null : target)
      setTarget('')
    } catch (moveError) {
      setError(moveError.message)
    } finally {
      setMoving(false)
    }
  }
  return (
    <Panel title="Branch">
      <dl className="text-sm">
        <div className="grid grid-cols-[9rem_1fr] gap-3">
          <dt className="text-muted-foreground">Branch</dt>
          <dd className="text-foreground [overflow-wrap:anywhere]">{application.branchId ? application.branchName : 'No branch'}</dd>
        </div>
      </dl>
      {canMove ? (
        <div className="mt-4 border-t pt-4">
          <label htmlFor="move-branch" className="mb-1.5 block text-sm font-medium text-foreground">
            Move to another branch
          </label>
          <div className="flex flex-wrap gap-2">
            <Select id="move-branch" value={target} onChange={(event) => setTarget(event.target.value)} className="min-w-0 flex-1 sm:max-w-xs">
              <option value="">Choose a branch</option>
              {branches
                .filter((branch) => branch.id !== current)
                .map((branch) => (
                  <option key={branch.id} value={branch.id}>
                    {branch.name}
                  </option>
                ))}
              {current ? <option value="__none">No branch</option> : null}
            </Select>
            <Button variant="outline" onClick={() => { if (target) move() }} disabled={moving || !target}>
              {moving ? <Loader2 className="animate-spin" /> : null}
              Move
            </Button>
          </div>
          <FormError message={error} />
        </div>
      ) : null}
    </Panel>
  )
}
