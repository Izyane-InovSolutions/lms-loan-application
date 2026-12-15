import React from 'react'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import { Button } from '@/shared/ui/button'

export const PAGE_SIZES = [10, 25, 50, 100]

/** The page numbers to offer: the first, the last, and two either side of this one, with gaps as null. */
export const pageNumbers = (page, pages) => {
  const wanted = new Set([1, pages, page - 2, page - 1, page, page + 1, page + 2].filter((n) => n >= 1 && n <= pages))
  const sorted = [...wanted].sort((a, b) => a - b)
  return sorted.flatMap((n, index) => (index && n - sorted[index - 1] > 1 ? [null, n] : [n]))
}

/** Below the list: which rows these are, the pages to go to, and how many rows a page shows. */
export function Pager({ page, pages, pageSize, total, onPage, onPageSize }) {
  const from = (page - 1) * pageSize + 1
  const to = Math.min(total, page * pageSize)
  return (
    <nav aria-label="Pages" className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-muted-foreground">
        <span>
          Showing <span className="font-medium tabular-nums text-foreground">{from.toLocaleString()}–{to.toLocaleString()}</span> of{' '}
          <span className="font-medium tabular-nums text-foreground">{total.toLocaleString()}</span>
        </span>
        <label className="flex items-center gap-2">
          Rows per page
          <select
            value={pageSize}
            onChange={(event) => onPageSize(Number(event.target.value))}
            className="h-8 rounded-md border border-input bg-background px-2 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {PAGE_SIZES.map((size) => (
              <option key={size} value={size}>
                {size}
              </option>
            ))}
          </select>
        </label>
      </div>
      {pages > 1 ? (
        <div className="flex flex-wrap items-center gap-1">
          <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => onPage(page - 1)} aria-label="Previous page">
            <ChevronLeft />
            <span className="hidden sm:inline">Previous</span>
          </Button>
          {pageNumbers(page, pages).map((n, index) =>
            n === null ? (
              <span key={`gap-${index}`} className="px-1.5 text-sm text-muted-foreground" aria-hidden="true">
                …
              </span>
            ) : (
              <Button
                key={n}
                variant={n === page ? 'default' : 'outline'}
                size="sm"
                className="min-w-9 tabular-nums"
                aria-label={`Page ${n}`}
                aria-current={n === page ? 'page' : undefined}
                onClick={() => n !== page && onPage(n)}
              >
                {n}
              </Button>
            )
          )}
          <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => onPage(page + 1)} aria-label="Next page">
            <span className="hidden sm:inline">Next</span>
            <ChevronRight />
          </Button>
        </div>
      ) : null}
    </nav>
  )
}
