import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, toQuery } from '@/shared/api/client'

// Everything about the ledger lives under one prefix, so a search, an export, an erasure or a
// ledger edit (any of which can touch an entry) reloads the open page and the list of entries to link.
export const keys = {
  ledgerAll: ['data-requests', 'ledger'],
  ledger: (params) => ['data-requests', 'ledger', 'page', params],
  linkable: ['data-requests', 'ledger', 'linkable'],
}

const withLink = (path, params = {}, requestId) => `${path}${toQuery({ ...params, requestId: requestId || undefined })}`

/** One page of the request ledger; resolves to { items, total, page, pageSize }. The previous page stays up while the next loads. */
export function useLedger({ status, type, sort, page }) {
  return useQuery({
    queryKey: keys.ledger({ status, type, sort, page }),
    queryFn: ({ signal }) => api(`/admin/data-requests/ledger${toQuery({ status: status === 'all' ? undefined : status, type, sort, dir: 'asc', page })}`, { signal }),
    staleTime: 0,
    placeholderData: keepPreviousData,
  })
}

/** The unfinished entries a search can be linked to; empty when they can't be loaded. */
export function useLinkableRequests() {
  const query = useQuery({
    queryKey: keys.linkable,
    queryFn: ({ signal }) => api(`/admin/data-requests/ledger${toQuery({ status: 'active', pageSize: 100 })}`, { signal }),
    staleTime: 0,
  })
  return query.data?.items ?? NONE
}

const NONE = []

function useLedgerChange(request) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: request,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.ledgerAll }),
  })
}

export const useLogRequest = () => useLedgerChange((body) => api('/admin/data-requests/ledger', { method: 'POST', body }))
export const useUpdateRequest = () => useLedgerChange(({ id, body }) => api(`/admin/data-requests/ledger/${id}`, { method: 'PATCH', body }))

/** Looks a person up by email (audited, and it can update a linked entry). */
export const useFindPerson = () => useLedgerChange(({ email, requestId }) => api(withLink('/admin/data-requests', { email }, requestId)))

/** What an erasure would remove; resolves to the preview. Read on demand when the dialog opens. */
export const usePreviewErasure = () => useMutation({ mutationFn: (email) => api(`/admin/data-requests/preview?email=${encodeURIComponent(email)}`) })

/** Resolves to { erased }. */
export const useErasePerson = () =>
  useLedgerChange(({ email, confirm, requestId }) => api('/admin/data-requests/erase', { method: 'POST', body: { email, confirm, requestId: requestId || undefined } }))

/**
 * A person's data as a file. The answer is the file itself, not JSON, so it can't go through api():
 * resolves to { blob, filename }, and throws the server's message when it refuses.
 */
export const useExportPerson = () =>
  useLedgerChange(async ({ email, requestId }) => {
    const response = await fetch(`/api/v1${withLink('/admin/data-requests/export', { email }, requestId)}`, { credentials: 'same-origin' })
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      throw new Error(body.message || 'The export failed. Please try again.')
    }
    const filename = /filename="([^"]+)"/.exec(response.headers.get('Content-Disposition') || '')?.[1] || 'personal-data.json'
    return { blob: await response.blob(), filename }
  })
