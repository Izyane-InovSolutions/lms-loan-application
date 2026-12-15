import { QueryClient } from '@tanstack/react-query'

/** Defaults for server data: no refetch on focus (forms keep their edits), one retry, never on a 4xx. */
export function createQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        refetchOnWindowFocus: false,
        retry: (count, error) => count < 1 && !(error?.status >= 400 && error?.status < 500),
        staleTime: 30_000,
      },
      mutations: { retry: false },
    },
  })
}
