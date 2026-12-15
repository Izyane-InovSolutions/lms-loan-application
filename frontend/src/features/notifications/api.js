import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/shared/api/client'

export const keys = {
  list: ['notifications', 'list'],
}

export const POLL_MS = 60 * 1000

/**
 * The latest notifications and the unread count. Polls once a minute, in a background tab too, and
 * again when the window regains focus; a failed poll is silent and keeps what is shown.
 */
export function useNotifications() {
  return useQuery({
    queryKey: keys.list,
    queryFn: ({ signal }) => api('/notifications', { signal }),
    staleTime: 0,
    refetchInterval: POLL_MS,
    refetchIntervalInBackground: true,
    refetchOnWindowFocus: true,
    retry: false,
  })
}

export function useMarkRead() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id) => api('/notifications/read', { method: 'POST', body: { ids: [id] } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.list, exact: true }),
  })
}

/** Marks every notification read; the cached list updates at once from the answer. */
export function useMarkAllRead() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api('/notifications/read', { method: 'POST', body: { all: true } }),
    onSuccess: ({ unread }) =>
      queryClient.setQueryData(keys.list, (prev) =>
        prev && { ...prev, unread, notifications: prev.notifications.map((item) => ({ ...item, readAt: item.readAt || new Date().toISOString() })) }
      ),
  })
}
