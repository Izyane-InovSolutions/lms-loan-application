import { getSetting } from './settings.js'
import { activeUser } from './attribution.js'
import { branchLabel } from '../../src/config/branches.js'

/** The branches in Settings → Branches; `activeOnly` leaves out retired ones. */
export const listBranches = async ({ activeOnly = false } = {}) => {
  const list = (await getSetting('branches')).list || []
  return activeOnly ? list.filter((branch) => branch.active !== false) : list
}

/** Whether `person` sees cases of `branchId` (visibility.js): any case with none, else their branch or none of their own. */
export const seesBranch = (person, branchId) => !branchId || !person.branchId || person.branchId === branchId || person.role === 'admin'

/**
 * The branch a draft will file to whatever the applicant picks: the branch of the staff
 * member who started it (submit credits them, applications.js). `{ id, name }` or null.
 */
export const filingBranchOf = async (draft) => {
  if (!draft?.attribution?.startedByStaff) return null
  const starter = await activeUser(draft.attribution.sourcedBy)
  if (!starter?.branchId) return null
  return { id: starter.branchId, name: branchLabel(await listBranches(), starter.branchId) }
}
