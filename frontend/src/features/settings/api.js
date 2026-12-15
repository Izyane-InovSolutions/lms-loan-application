import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/shared/api/client'

// Every settings query key starts with 'settings'. `settings` is the whole /settings payload; the
// others are separate documents. Invalidate one by its exact key, never the 'settings' prefix.
export const keys = {
  settings: ['settings', 'all'],
  templates: ['settings', 'templates'],
  templateStages: ['settings', 'templateStages'],
  legal: (kind) => ['settings', 'legal', kind],
  wipe: ['settings', 'wipe'],
}

/** The whole /settings payload: { settings, integrations, legalPlaceholders, ... }. */
export function useSettings() {
  return useQuery({ queryKey: keys.settings, queryFn: ({ signal }) => api('/settings', { signal }) })
}

/** Refetches /settings. Groups whose data did not change keep their identity (structural sharing),
 *  so a form that is part-way through an edit is not reset by it. */
export function useRefreshSettings() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: keys.settings, exact: true })
}

/** Saves one settings group whole. On success only that group in the cached payload is replaced. */
export function useSaveSettingGroup(key) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body) => api(`/settings/${key}`, { method: 'PUT', body }),
    onSuccess: (response) => {
      queryClient.setQueryData(keys.settings, (old) =>
        old ? { ...old, settings: { ...old.settings, [key]: response[key] } } : old,
      )
    },
  })
}

/** "Test connection" for kind: zra, lms, sms, kyc, crb or ai. mutateAsync(body) resolves to the result. */
export function useTestConnection(kind) {
  return useMutation({ mutationFn: (body) => api(`/settings/${kind}/test`, { method: 'POST', body }) })
}

/** The theme and the name and letterhead are all saved as the `branding` setting. */
export function useSaveBranding() {
  return useMutation({ mutationFn: (body) => api('/settings/branding', { method: 'PUT', body }) })
}

export function useResetLogo() {
  return useMutation({ mutationFn: () => api('/admin/branding/logo', { method: 'DELETE' }) })
}

/** 'seed' or 'clear' the demonstration data. */
export function useDemoData(action) {
  return useMutation({ mutationFn: () => api(`/demo/${action}`, { method: 'POST', body: { count: 60 } }) })
}

// --- Offer documents ---

export function useTemplates() {
  return useQuery({ queryKey: keys.templates, queryFn: ({ signal }) => api('/admin/templates', { signal }) })
}

export function useSaveDocumentKinds() {
  return useMutation({ mutationFn: (kinds) => api('/settings/documents', { method: 'PUT', body: { kinds } }) })
}

export function useTemplateAction(kind) {
  return useMutation({
    mutationFn: ({ action, body }) => {
      if (action === 'save') return api(`/admin/templates/${kind}/draft`, { method: 'PUT', body })
      if (action === 'discard') return api(`/admin/templates/${kind}/draft`, { method: 'DELETE' })
      return api(`/admin/templates/${kind}/publish`, { method: 'POST' })
    },
  })
}

export function useTemplateStages() {
  return useQuery({ queryKey: keys.templateStages, queryFn: ({ signal }) => api('/admin/workflow/documents', { signal }) })
}

export function useSaveTemplateStages() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ kind, stages }) => api(`/admin/workflow/documents/${kind}`, { method: 'PUT', body: { stages } }),
    onSuccess: (result) => queryClient.setQueryData(keys.templateStages, result),
  })
}

export function useMoveCases() {
  return useMutation({ mutationFn: () => api('/admin/workflow/move-cases', { method: 'POST', body: {} }) })
}

/** Refetches the offer documents list after a change to it. */
export function useRefreshTemplates() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: keys.templates, exact: true })
}

// --- Terms and privacy ---

export function useLegalDocument(kind) {
  return useQuery({ queryKey: keys.legal(kind), queryFn: ({ signal }) => api(`/admin/legal/${kind}`, { signal }) })
}

export function useLegalAction(kind) {
  return useMutation({
    mutationFn: ({ action, body }) => {
      if (action === 'save') return api(`/admin/legal/${kind}/draft`, { method: 'PUT', body })
      if (action === 'discard') return api(`/admin/legal/${kind}/draft`, { method: 'DELETE' })
      return api(`/admin/legal/${kind}/publish`, { method: 'POST' })
    },
  })
}

export function useRefreshLegal(kind) {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: keys.legal(kind), exact: true })
}

// --- Danger zone ---

/** Record counts for the wipe dialog; read fresh every time the dialog opens. */
export function useWipeInfo(open) {
  return useQuery({
    queryKey: keys.wipe,
    queryFn: ({ signal }) => api('/admin/wipe', { signal }),
    enabled: open,
    staleTime: 0,
    gcTime: 0,
    retry: false,
  })
}

export function useWipe() {
  return useMutation({ mutationFn: (body) => api('/admin/wipe', { method: 'POST', body }) })
}
