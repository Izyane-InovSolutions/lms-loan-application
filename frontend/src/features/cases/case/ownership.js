/*
 * Whose case it is decides what this person sees at every stage until it closes, as the
 * server decides (api/_lib/workflow.js holdsCase): its holder is whoever took it at this
 * stage, or (at a stage that names no roles) its officer. Not taken: only taking (or
 * assigning) it. Someone else's: who has it, and reassigning for those who may. Changing
 * the case is the holder's alone; a colleague's decision (four eyes), notes and comments
 * stay open to others. Administrators always may. A legal officer takes the legal checks
 * rather than the case, and may verify once they have.
 *
 * `viewer`: { admin, legalOnly } about the person looking.
 */
export const caseOwnership = (application, workflow, userId, viewer = {}) => {
  const roleStage = Boolean(workflow?.state?.roles?.length)
  const ownerId = application.stateAssignee || (roleStage ? null : application.assignedOfficer) || null
  const gated = workflow?.state?.type !== 'final'
  const legalHolder = application.checks?.legalHolder
  const mine = (Boolean(ownerId) && ownerId === userId) || Boolean(viewer.legalOnly && legalHolder?.id === userId && legalHolder.state === application.state)
  return {
    mine,
    free: !ownerId,
    gated,
    ownerMay: !gated || mine || Boolean(viewer.admin),
    ownerName: ownerId && ownerId === application.assignedOfficer && application.assignedOfficerName ? application.assignedOfficerName : 'a colleague',
  }
}
