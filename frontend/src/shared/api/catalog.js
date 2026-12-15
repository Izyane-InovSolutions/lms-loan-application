import { useQuery } from '@tanstack/react-query'
import { api } from './client'

/*
 * The workspace's public catalogue (GET /api/v1/products): loan products, loan types, collateral,
 * the credit bureau setting, applicant verification, customer lookups and branches. Read once per
 * page load and shared by every screen (src/shared/hooks/useProducts.js); a failure is not repeated
 * until a screen that uses it mounts again.
 */
export const catalogKey = ['catalog']

export function useCatalogQuery(select) {
  return useQuery({
    queryKey: catalogKey,
    queryFn: ({ signal }) => api('/products', { signal }),
    select,
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
  })
}
