import { lazy } from 'react'

export { extractFiles, injectFiles } from './lib/fileTree.js'
export {
  LOCAL_DRAFT_MAX_AGE_MS,
  clearLocalDraft,
  isLocalDraftExpired,
  loadLocalDraft,
  saveLocalDraft,
  staleFilePaths,
} from './lib/localDraftStore.js'
export { fetchReferrer } from './api/applicationsApi.js'
export { extractDraftErrorMessage, hydrateDraftFiles, requestOtp, verifyOtp } from './api/draftApi.js'
export { fromVerdict, usePolicyVerdicts } from './hooks/usePolicyVerdicts.js'
export { useLoanPurposes } from './hooks/useLoanPurposes.js'

// The route's page is loaded on demand, so the landing page (which imports this index for the
// calls above) does not download the wizard.
export const DashboardPage = lazy(() => import('./pages/ApplyPage.jsx'))
