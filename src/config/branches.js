/*
 * The lender's branches (Settings → Branches): { id, name, town, phone, active }.
 * Shared by the API, which enforces them, and the screens, which show them.
 */

export const BRANCH_ID_PATTERN = /^[a-z0-9][a-z0-9-]{1,39}$/

/** A branch's name, "No branch" when none is set, or the id itself when it is no longer listed. */
export const branchLabel = (branches, id) => {
  if (!id) return 'No branch'
  return (branches || []).find((branch) => branch.id === id)?.name || id
}
