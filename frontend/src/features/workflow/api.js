import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/shared/api/client'

export const keys = {
  workflow: ['workflow'],
}

/**
 * The published workflow, the draft being edited, the version history and the document kinds. The editor
 * copies the definition into local state once, when it first has it, and takes a new one only from the
 * result of its own publish, discard, move or restore. A refetch therefore never touches unsaved edits.
 * Nothing is kept once the page closes (gcTime 0), so opening it always reads the server.
 */
export function useWorkflow() {
  return useQuery({
    queryKey: keys.workflow,
    queryFn: ({ signal }) => api('/admin/workflow', { signal }),
    gcTime: 0,
  })
}

function useWorkflowCache() {
  const queryClient = useQueryClient()
  return {
    /** Puts the draft the server returned into the cached workflow, leaving the rest as it is. */
    setDraft: (draft) => queryClient.setQueryData(keys.workflow, (previous) => (previous ? { ...previous, draft } : previous)),
    /**
     * Reads the whole workflow again and stores it, after a write that went through. Resolves to
     * { workflow } or, when the read failed, { reloadError }: the write still counts as done.
     */
    reload: async () => {
      try {
        const fresh = await api('/admin/workflow')
        queryClient.setQueryData(keys.workflow, fresh)
        return { workflow: fresh }
      } catch (reloadError) {
        return { reloadError }
      }
    },
  }
}

/** Saves the definition as the draft; mutateAsync(definition) resolves to { draft }. */
export function useSaveWorkflowDraft() {
  const cache = useWorkflowCache()
  return useMutation({
    mutationFn: (definition) => api('/admin/workflow/draft', { method: 'PUT', body: { definition } }),
    onSuccess: (result) => cache.setDraft(result.draft),
  })
}

/** Brings an earlier version back as the draft; mutateAsync(version) resolves to { draft }. */
export function useRestoreWorkflowVersion() {
  const cache = useWorkflowCache()
  return useMutation({
    mutationFn: (version) => api('/admin/workflow/restore', { method: 'POST', body: { version } }),
    onSuccess: (result) => cache.setDraft(result.draft),
  })
}

/**
 * Publishes the draft, saving the definition first when it has unsaved edits or there is no draft yet;
 * mutateAsync({ definition, save }) resolves to { workflow } or { reloadError }.
 */
export function usePublishWorkflow() {
  const cache = useWorkflowCache()
  return useMutation({
    mutationFn: async ({ definition, save }) => {
      if (save) await api('/admin/workflow/draft', { method: 'PUT', body: { definition } })
      await api('/admin/workflow/publish', { method: 'POST', body: {} })
      return cache.reload()
    },
  })
}

/** Throws the draft away; mutateAsync({ hasServerDraft }) resolves to { workflow } or { reloadError }. */
export function useDiscardWorkflowDraft() {
  const cache = useWorkflowCache()
  return useMutation({
    mutationFn: async ({ hasServerDraft }) => {
      if (hasServerDraft) await api('/admin/workflow/draft', { method: 'DELETE' })
      return cache.reload()
    },
  })
}

/** Moves open cases to the published version; mutateAsync() resolves to { moved, kept, workflow } or { moved, kept, reloadError }. */
export function useMoveWorkflowCases() {
  const cache = useWorkflowCache()
  return useMutation({
    mutationFn: async () => {
      const { moved, kept } = await api('/admin/workflow/move-cases', { method: 'POST', body: {} })
      return { moved, kept, ...(await cache.reload()) }
    },
  })
}
