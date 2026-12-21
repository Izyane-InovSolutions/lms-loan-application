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
  loanPolicies: ['settings', 'loanPurposes'],
  loanPolicyReadiness: ['settings', 'loanPurposes', 'readiness'],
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

/** Marks the cached /settings payload stale without refetching it: a form on screen keeps its edits,
 *  and the next time Settings mounts it fetches fresh. For saves that don't write the cache themselves. */
export function useMarkSettingsStale() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: keys.settings, exact: true, refetchType: 'none' })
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
  const markStale = useMarkSettingsStale()
  return useMutation({ mutationFn: (body) => api('/settings/branding', { method: 'PUT', body }), onSuccess: markStale })
}

export function useResetLogo() {
  const markStale = useMarkSettingsStale()
  return useMutation({ mutationFn: () => api('/admin/branding/logo', { method: 'DELETE' }), onSuccess: markStale })
}

// A multipart upload keeps the server's own message, or "The upload failed.", as the file inputs always did.
const uploadFailed = (error) =>
  error?.status > 0 && !error.data?.message ? Object.assign(new Error('The upload failed.'), { status: error.status, data: error.data }) : error

export function useUploadLogo() {
  const markStale = useMarkSettingsStale()
  return useMutation({
    mutationFn: async (file) => {
      const form = new FormData()
      form.append('file', file)
      try {
        return await api('/admin/branding/logo', { method: 'POST', body: form })
      } catch (error) {
        throw uploadFailed(error)
      }
    },
    onSuccess: markStale,
  })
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
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (kinds) => api('/settings/documents', { method: 'PUT', body: { kinds } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: keys.templates, exact: true })
    },
  })
}

/** action: 'save' (body { title, body }), 'discard' or 'publish'. Refetches the documents list. */
export function useTemplateAction(kind) {
  const queryClient = useQueryClient()
  return useMutation({
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: keys.templates, exact: true })
    },
    mutationFn: ({ action, body }) => {
      if (action === 'save') return api(`/admin/templates/${kind}/draft`, { method: 'PUT', body })
      if (action === 'discard') return api(`/admin/templates/${kind}/draft`, { method: 'DELETE' })
      return api(`/admin/templates/${kind}/publish`, { method: 'POST' })
    },
  })
}

/** Uploads the lender's own PDF as the draft of a document. */
export function useUploadTemplate(kind) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ title, file }) => {
      const form = new FormData()
      form.append('title', title)
      form.append('file', file)
      try {
        return await api(`/admin/templates/${kind}/upload`, { method: 'POST', body: form })
      } catch (error) {
        throw uploadFailed(error)
      }
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: keys.templates, exact: true })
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

// --- Terms and privacy ---

export function useLegalDocument(kind) {
  return useQuery({ queryKey: keys.legal(kind), queryFn: ({ signal }) => api(`/admin/legal/${kind}`, { signal }) })
}

/** action: 'save' (body { title, body }), 'discard' or 'publish'. Refetches the document (the mutation
 *  settles after it) and, on publish, /settings, whose legalPlaceholders flag changes. */
export function useLegalAction(kind) {
  const queryClient = useQueryClient()
  return useMutation({
    onSuccess: async (_result, { action }) => {
      if (action === 'publish') queryClient.invalidateQueries({ queryKey: keys.settings, exact: true })
      await queryClient.invalidateQueries({ queryKey: keys.legal(kind), exact: true })
    },
    mutationFn: ({ action, body }) => {
      if (action === 'save') return api(`/admin/legal/${kind}/draft`, { method: 'PUT', body })
      if (action === 'discard') return api(`/admin/legal/${kind}/draft`, { method: 'DELETE' })
      return api(`/admin/legal/${kind}/publish`, { method: 'POST' })
    },
  })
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

// --- Buyouts and clearance (the loan purposes' rules) ---

const LOAN_POLICIES = '/settings/loanPurposes'

/** The rules for buyouts and clearance letters, with their versions; null on a server without them (or for a role that can't read them). */
export function useLoanPolicies() {
  return useQuery({
    queryKey: keys.loanPolicies,
    queryFn: ({ signal }) =>
      api(LOAN_POLICIES, { signal }).catch((error) => {
        if ([403, 404].includes(error.status)) return null
        throw error
      }),
  })
}

/** Whether the feature can be switched on, read only when `asked` and afresh each time ({ ready, checks }). */
export function useLoanPolicyReadiness(asked) {
  return useQuery({
    queryKey: keys.loanPolicyReadiness,
    queryFn: ({ signal }) => api(`${LOAN_POLICIES}/readiness`, { signal }),
    enabled: Boolean(asked),
    staleTime: 0,
    gcTime: 0,
    retry: false,
  })
}

/** Saves the rules as a draft (PUT, body from bodyOf) or runs one step of their life ({ path, body }, POST); the answer is the new overview. */
export function useLoanPolicyChange() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ path = LOAN_POLICIES, method = 'POST', body }) => api(path, { method, body }),
    onSuccess: (overview) => queryClient.setQueryData(keys.loanPolicies, overview),
  })
}
