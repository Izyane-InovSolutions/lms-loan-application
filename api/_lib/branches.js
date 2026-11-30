import { getSetting } from './settings.js'

/** The branches in Settings → Branches; `activeOnly` leaves out retired ones. */
export const listBranches = async ({ activeOnly = false } = {}) => {
  const list = (await getSetting('branches')).list || []
  return activeOnly ? list.filter((branch) => branch.active !== false) : list
}

/** Whether `person` sees cases of `branchId` (visibility.js): any case with none, else their branch or none of their own. */
export const seesBranch = (person, branchId) => !branchId || !person.branchId || person.branchId === branchId || person.role === 'admin'
