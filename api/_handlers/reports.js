import { and, asc, desc, eq, gte, inArray, isNotNull, isNull, lt, ne, sql } from 'drizzle-orm'
import { alias } from 'drizzle-orm/pg-core'
import { scopeFor } from '../_lib/applications.js'
import { branchCondition } from '../_lib/visibility.js'
import { draftBranch } from '../_lib/drafts.js'
import { getDb, schema } from '../_lib/db/client.js'
import { fail } from '../_lib/http.js'
import { requireUser } from '../_lib/rbac.js'
import { listRoles } from '../_lib/roles.js'
import { OPEN_STATUSES, statusLabel } from '../../src/config/applications.js'
import { BRANCH_ID_PATTERN } from '../../src/config/branches.js'
import { listBranches } from '../_lib/branches.js'
import { COMPARED_PERIODS, DEFAULT_PERIOD, isPeriod, periodDates, periodLabel, periodRange } from '../../src/config/reportPeriods.js'

const { applications, applicationDrafts, applicationEvents, users } = schema
const manager = alias(users, 'manager')

const int = (value) => Number(value) || 0
const money = (value) => Number(value) || 0

/*
 * Agent performance (Agents page). An agent is someone whose role brings business in
 * (applications.assist) without leading a team (team.lead): a direct sales agent by
 * default. Who is listed follows the viewer's scope: everyone for "all" (sales managers,
 * administrators), the agents who report to them for "team" (relationship managers).
 *
 * Periods are on the Lusaka calendar (src/config/reportPeriods.js), and each figure is
 * counted when its own event happened, so a month's figures can be paid on: brought in by
 * the day it was submitted, approved or declined by the day it was decided, paid out by
 * the day it was paid out (its status change on the case timeline), withdrawn or lapsed by
 * the day that happened. Open applications, drafts and last activity are as of now.
 */

/** The agent roles, by key, with their labels. */
const agentRoles = async () =>
  Object.fromEntries(
    (await listRoles()).filter((role) => role.permissions.includes('applications.assist') && !role.permissions.includes('team.lead')).map((role) => [role.key, role.label])
  )

/** The agents `viewer` may see, optionally just one. */
const agentsVisibleTo = async (db, viewer, roleLabels, onlyId = null) => {
  if (!Object.keys(roleLabels).length) return []
  const reach = viewer.scope === 'all' ? null : viewer.scope === 'team' ? eq(users.managerId, viewer.id) : eq(users.id, viewer.id)
  return db
    .select({ id: users.id, name: users.name, email: users.email, phone: users.phone, role: users.role, status: users.status, createdAt: users.createdAt, managerId: users.managerId, managerName: manager.name })
    .from(users)
    .leftJoin(manager, eq(manager.id, users.managerId))
    .where(and(inArray(users.role, Object.keys(roleLabels)), ...(reach ? [reach] : []), ...(onlyId ? [eq(users.id, onlyId)] : [])))
}

/** `column` within a period's range; nothing for all time. */
const within = (column, { from, to }) => (from ? and(gte(column, from), lt(column, to)) : undefined)
const sqlWithin = (expression, { from, to }) => (from ? sql`${expression} >= ${from} and ${expression} < ${to}` : sql`true`)

/**
 * When each application first reached a status, from the case timeline: payouts, and
 * withdrawals or lapses. An application without that entry (from before the timeline
 * recorded it) falls back to the date given, so it is still counted somewhere.
 */
const firstReached = (db, statuses, name) =>
  db
    .select({ applicationId: applicationEvents.applicationId, at: sql`min(${applicationEvents.at})`.as(`${name}_at`) })
    .from(applicationEvents)
    .where(inArray(applicationEvents.toStatus, statuses))
    .groupBy(applicationEvents.applicationId)
    .as(name)

/**
 * Figures for a period ({ from, to }), each counted by its own date, grouped by `key` (an
 * applications column or expression) over the applications `where` picks. Shared by the
 * Agents report (by who brought a case in) and the Branches report (by the case's branch).
 */
const figuresBy = async (db, { key, where }, range) => {
  const payouts = firstReached(db, ['disbursed'], 'payouts')
  const closings = firstReached(db, ['withdrawn', 'expired'], 'closings')
  const paidOn = sql`coalesce(${payouts.at}, ${applications.updatedAt})`
  const closedOn = sql`coalesce(${closings.at}, ${applications.withdrawnAt}, ${applications.updatedAt})`
  const mine = where
  const agentId = key
  const [brought, decided, paid, closed] = await Promise.all([
    db
      .select({
        agentId,
        submitted: sql`count(*)`,
        requested: sql`coalesce(sum(${applications.amount}), 0)`,
        personal: sql`count(*) filter (where ${applications.loanType} = 'personal')`,
        business: sql`count(*) filter (where ${applications.loanType} = 'business')`,
      })
      .from(applications)
      .where(and(mine, within(applications.submittedAt, range)))
      .groupBy(agentId),
    db
      .select({
        agentId,
        // A decision stands even if the customer later withdraws or lets the offer lapse.
        approved: sql`count(*) filter (where ${applications.status} <> 'declined')`,
        declined: sql`count(*) filter (where ${applications.status} = 'declined')`,
        decisionDays: sql`avg(extract(epoch from (${applications.decidedAt} - ${applications.submittedAt})) / 86400)`,
      })
      .from(applications)
      .where(and(mine, isNotNull(applications.decidedAt), within(applications.decidedAt, range)))
      .groupBy(agentId),
    db
      .select({
        agentId,
        disbursed: sql`count(*)`,
        disbursedValue: sql`coalesce(sum(coalesce(${applications.approvedAmount}, ${applications.amount})), 0)`,
      })
      .from(applications)
      .leftJoin(payouts, eq(payouts.applicationId, applications.id))
      .where(and(mine, eq(applications.status, 'disbursed'), sqlWithin(paidOn, range)))
      .groupBy(agentId),
    db
      .select({ agentId, closed: sql`count(*)` })
      .from(applications)
      .leftJoin(closings, eq(closings.applicationId, applications.id))
      .where(and(mine, inArray(applications.status, ['withdrawn', 'expired']), sqlWithin(closedOn, range)))
      .groupBy(agentId),
  ])
  const merged = {}
  for (const rows of [brought, decided, paid, closed]) for (const row of rows) merged[row.agentId] = { ...merged[row.agentId], ...row }
  return Object.fromEntries(Object.entries(merged).map(([id, row]) => [id, figuresOf(row)]))
}

/** Each agent's figures, by agent id. `branch` (branchCondition) keeps a viewer with a branch to their branch's cases. */
const figuresIn = (db, ids, range, branch) => figuresBy(db, { key: applications.sourcedBy, where: and(inArray(applications.sourcedBy, ids), branch) }, range)

/** One agent's (or a team's) figures from query rows, with the approval rate worked out. */
const figuresOf = (row = {}) => {
  const approved = int(row.approved)
  const declined = int(row.declined)
  return {
    submitted: int(row.submitted),
    requested: money(row.requested),
    approved,
    declined,
    disbursed: int(row.disbursed),
    disbursedValue: money(row.disbursedValue),
    closed: int(row.closed),
    personal: int(row.personal),
    business: int(row.business),
    approvalRate: approved + declined ? approved / (approved + declined) : null,
    decisionDays: row.decisionDays === null || row.decisionDays === undefined ? null : Number(row.decisionDays),
  }
}

/** What each agent has on now: open applications, drafts in progress, and last activity (a submission or a draft save), by agent id. */
const activityOf = async (db, ids, branch, draftsBranch) => {
  const [latest, drafts] = await Promise.all([
    db
      .select({
        agentId: applications.sourcedBy,
        at: sql`max(${applications.submittedAt})`,
        open: sql`count(*) filter (where ${inArray(applications.status, OPEN_STATUSES)})`,
        openValue: sql`coalesce(sum(${applications.amount}) filter (where ${inArray(applications.status, OPEN_STATUSES)}), 0)`,
      })
      .from(applications)
      .where(and(inArray(applications.sourcedBy, ids), branch))
      .groupBy(applications.sourcedBy),
    db
      .select({ agentId: applicationDrafts.sourcedBy, count: sql`count(*)`, value: sql`coalesce(sum(${applicationDrafts.amount}), 0)`, lastSaved: sql`max(${applicationDrafts.updatedAt})` })
      .from(applicationDrafts)
      .where(and(inArray(applicationDrafts.sourcedBy, ids), gte(applicationDrafts.expiresAt, new Date()), draftsBranch))
      .groupBy(applicationDrafts.sourcedBy),
  ])
  const latestOf = Object.fromEntries(latest.map((row) => [row.agentId, row.at]))
  const openOf = Object.fromEntries(latest.map((row) => [row.agentId, row]))
  const draftsOf = Object.fromEntries(drafts.map((row) => [row.agentId, row]))
  return Object.fromEntries(
    ids.map((id) => {
      const last = [latestOf[id], draftsOf[id]?.lastSaved].filter(Boolean).map((value) => new Date(value)).sort((a, b) => b - a)[0] || null
      return [id, { open: int(openOf[id]?.open), openValue: money(openOf[id]?.openValue), drafts: int(draftsOf[id]?.count), draftsValue: money(draftsOf[id]?.value), lastActive: last ? last.toISOString() : null }]
    })
  )
}

const personOf = (person, roleLabels) => ({
  id: person.id,
  name: person.name,
  email: person.status === 'deleted' ? null : person.email,
  role: person.role,
  roleLabel: roleLabels[person.role],
  status: person.status,
  managerId: person.managerId,
  managerName: person.managerName,
})

/** Every agent the viewer may see, with their figures for one period. */
const agentReport = async (req, res, { query }) => {
  const viewer = await requireUser(req, { permission: 'reports.team' })
  const period = query.get('period') || DEFAULT_PERIOD
  if (!isPeriod(period)) fail(400, 'Choose this month, last month, a past month, 30, 60 or 90 days, or all time.', 'invalid_period')
  const db = await getDb()
  const roleLabels = await agentRoles()
  const people = await agentsVisibleTo(db, viewer, roleLabels)
  const about = { period, label: periodLabel(period), dates: periodDates(period) }
  if (!people.length) return { ...about, scope: viewer.scope, agents: [], totals: totalsOf([]) }

  const ids = people.map((person) => person.id)
  const [figures, activity] = await Promise.all([figuresIn(db, ids, periodRange(period), branchCondition(viewer)), activityOf(db, ids, branchCondition(viewer), draftBranch(viewer))])
  const agents = people
    .map((person) => ({ ...personOf(person, roleLabels), ...(figures[person.id] || figuresOf()), ...activity[person.id] }))
    // Switched-off agents only while they have figures to show.
    .filter((agent) => !['disabled', 'deleted'].includes(agent.status) || agent.submitted || agent.drafts)
    .sort((a, b) => b.submitted - a.submitted || b.disbursedValue - a.disbursedValue || a.name.localeCompare(b.name))

  return { ...about, scope: viewer.scope, agents, totals: totalsOf(agents) }
}

/**
 * One agent, for their page in Agents: every figure for each period side by side (this
 * month, last month, 30, 60 and 90 days, all time, and a past month chosen on the list),
 * what they have on now, and their latest applications. A 404,
 * not a 403, for an agent outside the viewer's reach, so it doesn't confirm they exist.
 */
const agentDetail = async (req, res, { params, query }) => {
  const viewer = await requireUser(req, { permission: 'reports.team' })
  // The usual periods, plus a past month chosen on the list.
  const chosen = query.get('period')
  const sameAs = (a, b) => periodRange(a).from?.getTime() === periodRange(b).from?.getTime() && periodRange(a).to?.getTime() === periodRange(b).to?.getTime()
  const extra = chosen && isPeriod(chosen) && !COMPARED_PERIODS.some((period) => period === chosen || sameAs(period, chosen))
  const columns = extra ? [chosen, ...COMPARED_PERIODS] : COMPARED_PERIODS
  if (!/^[0-9a-f-]{36}$/i.test(String(params.id))) fail(404, 'Agent not found.', 'not_found')
  const db = await getDb()
  const roleLabels = await agentRoles()
  const [person] = await agentsVisibleTo(db, viewer, roleLabels, params.id)
  if (!person) fail(404, 'Agent not found.', 'not_found')

  const [byPeriod, activity, recent] = await Promise.all([
    Promise.all(columns.map(async (period) => [period, (await figuresIn(db, [person.id], periodRange(period), branchCondition(viewer)))[person.id] || figuresOf()])),
    activityOf(db, [person.id], branchCondition(viewer), draftBranch(viewer)),
    db
      .select({ id: applications.id, reference: applications.reference, applicantName: applications.applicantName, companyName: applications.companyName, loanType: applications.loanType, amount: applications.amount, status: applications.status, submittedAt: applications.submittedAt })
      .from(applications)
      // Only the cases the viewer may open (applications.js): the figures above are counts, these are links.
      .where(and(eq(applications.sourcedBy, person.id), await scopeFor(viewer)))
      .orderBy(desc(applications.submittedAt))
      .limit(8),
  ])

  return {
    scope: viewer.scope,
    agent: { ...personOf(person, roleLabels), phone: person.phone, joinedAt: person.createdAt, ...activity[person.id] },
    periods: byPeriod.map(([period, figures]) => ({ period, label: periodLabel(period), dates: periodDates(period), ...figures })),
    recent,
  }
}

/** The whole team's figures: sums, with the rates worked out again from them. */
const totalsOf = (agents) => {
  const sum = (key) => agents.reduce((total, agent) => total + agent[key], 0)
  const approved = sum('approved')
  const declined = sum('declined')
  return {
    agents: agents.length,
    active: agents.filter((agent) => agent.submitted || agent.drafts).length,
    submitted: sum('submitted'),
    requested: sum('requested'),
    open: sum('open'),
    openValue: sum('openValue'),
    approved,
    declined,
    disbursed: sum('disbursed'),
    disbursedValue: sum('disbursedValue'),
    closed: sum('closed'),
    drafts: sum('drafts'),
    approvalRate: approved + declined ? approved / (approved + declined) : null,
  }
}

/*
 * Branch performance (Branches page), administrators only. A branch's figures count every
 * case whose branch it is, whoever brought it in, each by its own date as above; cases with
 * no branch are the "none" bucket. Staff and open cases are as of now.
 */

const NO_BRANCH = { id: 'none', name: 'No branch', town: '', phone: '', active: true }
const branchKey = sql`coalesce(${applications.branchId}, 'none')`

const requireAdmin = async (req, query) => {
  const viewer = await requireUser(req)
  if (viewer.role !== 'admin') fail(403, 'Only an administrator can see branch performance.', 'forbidden')
  const period = query.get('period') || DEFAULT_PERIOD
  if (!isPeriod(period)) fail(400, 'Choose this month, last month, a past month, 30, 60 or 90 days, or all time.', 'invalid_period')
  return { period, about: { period, label: periodLabel(period), dates: periodDates(period) } }
}

/** Roles a branch means something for: not administrators, nor a partner's staff. */
const branchRoles = async () => (await listRoles()).filter((role) => role.key !== 'admin' && role.scope !== 'partner')

/** Open cases (count, value) by branch key, as of now. */
const openBy = async (db, where) =>
  Object.fromEntries(
    (
      await db
        .select({ key: branchKey, open: sql`count(*)`, openValue: sql`coalesce(sum(${applications.amount}), 0)` })
        .from(applications)
        .where(and(inArray(applications.status, OPEN_STATUSES), where))
        .groupBy(branchKey)
    ).map((row) => [row.key, { open: int(row.open), openValue: money(row.openValue) }])
  )

const branchOf = ({ id, name, town = '', phone = '', active }) => ({ id, name, town, phone, active: active !== false })

/** Every branch with its figures for one period. */
const branchReport = async (req, res, { query }) => {
  const { period, about } = await requireAdmin(req, query)
  const db = await getDb()
  const [branches, figures, open, staffRows, caseKeys] = await Promise.all([
    listBranches(),
    figuresBy(db, { key: branchKey, where: undefined }, periodRange(period)),
    openBy(db, undefined),
    // Staff who can work now: invited or active, in a role a branch means something for.
    branchRoles().then((roles) =>
      db
        .select({ branchId: users.branchId, count: sql`count(*)` })
        .from(users)
        .where(and(isNotNull(users.branchId), inArray(users.status, ['active', 'invited']), inArray(users.role, roles.map((role) => role.key))))
        .groupBy(users.branchId)
    ),
    db.select({ key: branchKey }).from(applications).groupBy(branchKey),
  ])
  const staffOf = Object.fromEntries(staffRows.map((row) => [row.branchId, int(row.count)]))
  const hasCases = new Set(caseKeys.map((row) => row.key))
  const rowOf = (branch) => ({ ...branchOf(branch), staff: staffOf[branch.id] || 0, ...(figures[branch.id] || figuresOf()), ...(open[branch.id] || { open: 0, openValue: 0 }) })
  const listed = [
    ...branches.filter((branch) => branch.active !== false),
    // A retired branch only while it still has staff or cases.
    ...branches.filter((branch) => branch.active === false && (staffOf[branch.id] || hasCases.has(branch.id))),
    ...(hasCases.has('none') ? [NO_BRANCH] : []),
  ].map(rowOf)
  // The agents' totals without what only agents have (drafts, active agents), plus staff.
  const totals = totalsOf(listed.map((row) => ({ ...row, drafts: 0 })))
  for (const key of ['agents', 'active', 'drafts']) delete totals[key]
  return { ...about, branches: listed, totals: { ...totals, staff: listed.reduce((sum, row) => sum + row.staff, 0) } }
}

/** One branch (or "none"): its details, staff by role, figures for the period and open cases by stage. */
const branchDetail = async (req, res, { params, query }) => {
  const { period, about } = await requireAdmin(req, query)
  const id = String(params.id)
  const branch = id === 'none' ? NO_BRANCH : BRANCH_ID_PATTERN.test(id) ? (await listBranches()).find((entry) => entry.id === id) : null
  if (!branch) fail(404, 'Branch not found.', 'not_found')
  const db = await getDb()
  const roles = await branchRoles()
  const roleLabels = Object.fromEntries(roles.map((role) => [role.key, role.label]))
  const atBranch = id === 'none' ? isNull(applications.branchId) : eq(applications.branchId, id)
  const [figures, open, people, stages] = await Promise.all([
    figuresBy(db, { key: branchKey, where: atBranch }, periodRange(period)),
    openBy(db, atBranch),
    db
      .select({ id: users.id, name: users.name, email: users.email, role: users.role, status: users.status })
      .from(users)
      .where(
        and(
          id === 'none' ? and(isNull(users.branchId), eq(users.status, 'active')) : and(eq(users.branchId, id), ne(users.status, 'deleted')),
          roles.length ? inArray(users.role, roles.map((role) => role.key)) : sql`false`
        )
      )
      .orderBy(asc(users.name)),
    db
      .select({ status: applications.status, count: sql`count(*)`, value: sql`coalesce(sum(${applications.amount}), 0)` })
      .from(applications)
      .where(and(atBranch, inArray(applications.status, OPEN_STATUSES)))
      .groupBy(applications.status),
  ])
  const staff = people
    .map((person) => ({ ...person, roleLabel: roleLabels[person.role] || person.role }))
    .sort((a, b) => a.roleLabel.localeCompare(b.roleLabel) || a.name.localeCompare(b.name))
  const countOf = Object.fromEntries(stages.map((row) => [row.status, row]))
  return {
    ...about,
    branch: branchOf(branch),
    figures: { ...(figures[id] || figuresOf()), ...(open[id] || { open: 0, openValue: 0 }) },
    staff,
    stages: OPEN_STATUSES.filter((status) => countOf[status]).map((status) => ({ status, label: statusLabel(status), count: int(countOf[status].count), value: money(countOf[status].value) })),
  }
}

export const reportRoutes = [
  ['GET', '/reports/branches', branchReport],
  ['GET', '/reports/branches/:id', branchDetail],
  ['GET', '/reports/agents', agentReport],
  ['GET', '/reports/agents/:id', agentDetail],
]
