import { useMutation } from '@tanstack/react-query'
import { api } from '@/shared/api/client'
import { useMarkSettingsStale } from '@/features/settings'
import { editable } from './lib.js'

// The product catalogue is part of the /settings payload that Settings loads (products, loanTypes and
// collateral), so there is no query of its own: each save marks that payload stale once it succeeds, and
// the editors keep the saved state in their own copy until Settings mounts again.

/** Saves one product; resolves to { products }. */
export function useSaveProduct() {
  const markStale = useMarkSettingsStale()
  return useMutation({
    mutationFn: (product) => api('/settings/products', { method: 'PUT', body: { [product.id]: editable(product) } }),
    onSuccess: markStale,
  })
}

/** Deletes a product; resolves to { products, kept, applications }. */
export function useDeleteProduct() {
  const markStale = useMarkSettingsStale()
  return useMutation({
    mutationFn: (product) => api(`/settings/products/${product.id}`, { method: 'DELETE' }),
    onSuccess: markStale,
  })
}

/** Saves every loan category and its sub categories; resolves to { loanTypes }. */
export function useSaveLoanTypes() {
  const markStale = useMarkSettingsStale()
  return useMutation({
    mutationFn: (types) => api('/settings/loanTypes', { method: 'PUT', body: { types } }),
    onSuccess: markStale,
  })
}

/** Saves the whole collateral catalog ({ types, items }); resolves to { collateral }. */
export function useSaveCollateral() {
  const markStale = useMarkSettingsStale()
  return useMutation({
    mutationFn: (catalog) => api('/settings/collateral', { method: 'PUT', body: catalog }),
    onSuccess: markStale,
  })
}
