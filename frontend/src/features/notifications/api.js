import { useEffect } from 'react'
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
  const query = useQuery({
    queryKey: keys.list,
    queryFn: ({ signal }) => api('/notifications', { signal }),
    staleTime: 0,
    refetchInterval: POLL_MS,
    refetchIntervalInBackground: true,
    refetchOnWindowFocus: false,
    retry: false,
  })
  // The window's own 'focus' event, as before: Query's focus manager only hears the tab becoming visible,
  // which misses returning to a window that stayed visible (another monitor, side by side).
  const { refetch } = query
  useEffect(() => {
    const onFocus = () => refetch()
    window.addEventListener('focus', onFocus)
    return () => window.removeEventListener('focus', onFocus)
  }, [refetch])
  return query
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
