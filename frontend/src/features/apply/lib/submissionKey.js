// A fresh key for one submission: a retried submit files the application once (useApplySubmit).
export const newSubmissionKey = () =>
  typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`
