import { beforeAll, describe, expect, it, vi } from 'vitest'
import { createMemoryKv, client, draftPreparer, emailCode } from './helpers.js'

const kv = createMemoryKv()
vi.mock('../api/_lib/kv.js', () => ({ default: kv }))

const { default: handler } = await import('../api/v1/[...path].js')
const { putBlob } = await import('../api/_lib/blob.js')
const { getDb, schema } = await import('../api/_lib/db/client.js')
const { eq } = await import('drizzle-orm')
const { branchLabel } = await import('../src/config/branches.js')
const { settleBackgroundTasks } = await import('../api/_lib/after.js')

/*
 * Branches (src/config/branches.js): the setting, the branch on a staff member, and the
 * active ones on the public config the apply form reads.
 */

const prepareDraft = draftPreparer(kv, putBlob)
const admin = client(handler)
const applicant = client(handler)
const anonymous = client(handler)

const LUSAKA = { id: 'lusaka-main', name: 'Lusaka Main', town: 'Lusaka', phone: '', active: true }
const KITWE = { id: 'kitwe', name: 'Kitwe', active: true }
const save = (list) => admin.put('/settings/branches', { list })
const staff = (extra = {}) => ({ name: 'Branch Officer', email: `officer-${Math.random().toString(36).slice(2)}@example.com`, role: 'loan_officer', ...extra })

beforeAll(async () => {
  await admin.post('/auth/demo', { role: 'admin' })
})

describe('branches setting', () => {
  it('saves branches and returns them', async () => {
    const saved = await save([LUSAKA, KITWE])
    expect(saved.status, JSON.stringify(saved.body)).toBe(200)
    const read = await admin.get('/settings')
    expect(read.body.settings.branches.list).toEqual([LUSAKA, { id: 'kitwe', name: 'Kitwe', town: '', phone: '', active: true }])
  })

  it('rejects a bad id, duplicates and an empty name', async () => {
    expect((await save([{ ...KITWE, id: 'Kitwe!' }])).status).toBe(400)
    expect((await save([KITWE, KITWE])).status).toBe(400)
    expect((await save([{ ...KITWE, name: ' ' }])).status).toBe(400)
    // "none" is the No-branch bucket on the Branches page: no branch may take it.
    expect((await save([{ id: 'none', name: 'None' }])).status).toBe(400)
    expect((await save([{ name: 'None' }])).status).toBe(400)
  })

  it('labels a branch, or says there is none', () => {
    expect(branchLabel([LUSAKA], 'lusaka-main')).toBe('Lusaka Main')
    expect(branchLabel([LUSAKA], null)).toBe('No branch')
  })

  it('refuses to remove a branch a user or application uses, but allows retiring it', async () => {
    await save([LUSAKA, KITWE])
    const created = await admin.post('/users', staff({ branchId: 'kitwe' }))
    expect(created.status, JSON.stringify(created.body)).toBeLessThan(300)
    const removed = await save([LUSAKA])
    expect(removed.status).toBe(400)
    expect((await save([LUSAKA, { ...KITWE, active: false }])).status).toBe(200)
    // Restore, then point an application at Lusaka and try removing that one instead.
    await save([LUSAKA, KITWE])
    const { token, body } = await prepareDraft('branch-applicant@example.com')
    body.data.personalInfo.email = 'branch-applicant@example.com'
    const submitted = await applicant.post('/applications', body, { authorization: `Bearer ${token}` })
    expect(submitted.status, JSON.stringify(submitted.body)).toBe(200)
    const db = await getDb()
    await db.update(schema.applications).set({ branchId: 'lusaka-main' }).where(eq(schema.applications.id, submitted.body.id))
    expect((await save([{ ...KITWE }])).status).toBe(400)
    expect((await save([{ ...LUSAKA, active: false }, KITWE])).status).toBe(200)
  })
})

describe('staff branch', () => {
  beforeAll(async () => {
    await save([LUSAKA, KITWE, { id: 'old-town', name: 'Old Town', active: false }])
  })

  it('stores a branch on create and lists it', async () => {
    const created = await admin.post('/users', staff({ branchId: 'kitwe' }))
    expect(created.status, JSON.stringify(created.body)).toBeLessThan(300)
    const email = created.body.user.email
    expect(created.body.user.branchId).toBe('kitwe')
    const listed = (await admin.get('/users')).body.users.find((user) => user.email === email)
    expect(listed.branchId).toBe('kitwe')
  })

  it('rejects an unknown or retired branch', async () => {
    for (const branchId of ['nowhere', 'old-town']) {
      const response = await admin.post('/users', staff({ branchId }))
      expect(response.status).toBe(400)
      expect(response.body.code ?? response.body.error).toBe('invalid_branch')
    }
  })

  it('changes and clears the branch on update', async () => {
    const created = await admin.post('/users', staff({ branchId: 'kitwe' }))
    const id = created.body.user.id
    expect((await admin.patch(`/users/${id}`, { branchId: 'lusaka-main' })).body.user.branchId).toBe('lusaka-main')
    expect((await admin.patch(`/users/${id}`, { branchId: 'nowhere' })).status).toBe(400)
    expect((await admin.patch(`/users/${id}`, { branchId: null })).body.user.branchId).toBeNull()
  })

  it('shows the branch on the signed-in user', async () => {
    const me = await admin.get('/auth/me')
    expect(me.body.user).toHaveProperty('branchId', null)
  })
})

describe('public config', () => {
  it('lists only active branches, with id, name and town', async () => {
    await save([LUSAKA, KITWE, { id: 'old-town', name: 'Old Town', active: false }])
    const response = await anonymous.get('/products')
    expect(response.status).toBe(200)
    expect(response.body.branches).toEqual([
      { id: 'lusaka-main', name: 'Lusaka Main', town: 'Lusaka' },
      { id: 'kitwe', name: 'Kitwe', town: '' },
    ])
  })
})

/*
 * Task 2: which branch's staff see a case, the branch a new case gets, the first branch to
 * act on an unbranched case claiming it, and an admin moving a case.
 */
describe('branch visibility, new-case branch, claiming and moving', () => {
  const officerA = client(handler) // Lusaka Main
  const officerB = client(handler) // Kitwe
  const officerC = client(handler) // no branch
  let ids = {}
  let dsaCode
  let kitweCase
  let openCase

  const join = async (who, extra) => {
    const created = await admin.post('/users', staff(extra))
    expect(created.status, JSON.stringify(created.body)).toBeLessThan(300)
    if (who) {
      const token = decodeURIComponent(created.body.inviteUrl.split('token=')[1])
      const set = await who.post('/auth/password/set', { token, password: 'branch-officer-pass-1' })
      expect(set.status, JSON.stringify(set.body)).toBe(200)
    }
    return created.body.user
  }
  const submit = async (extra = {}, email = `branch-${Math.random().toString(36).slice(2)}@example.com`) => {
    const { token, body } = await prepareDraft(email)
    body.data.personalInfo.email = email
    return applicant.post('/applications', { ...body, ...extra }, { authorization: `Bearer ${token}` })
  }
  const submitted = async (extra) => {
    const response = await submit(extra)
    expect(response.status, JSON.stringify(response.body)).toBe(200)
    return response.body.id
  }
  const caseOf = async (id) => (await admin.get(`/applications/${id}`)).body
  const act = async (who, id, action, extra = {}) => {
    const { version } = (await caseOf(id)).application
    return who.post(`/applications/${id}/actions`, { action, version, ...extra })
  }
  const listed = async (who, id, query = '') => (await who.get(`/applications?pageSize=200${query}`)).body.applications.some((row) => row.id === id)
  const countRows = async () => (await getDb()).select({ id: schema.applications.id }).from(schema.applications).then((rows) => rows.length)

  beforeAll(async () => {
    await save([LUSAKA, KITWE, { id: 'retired-branch', name: 'Retired Branch', active: false }])
    ids.a = (await join(officerA, { name: 'Officer Lusaka', branchId: 'lusaka-main' })).id
    ids.b = (await join(officerB, { name: 'Officer Kitwe', branchId: 'kitwe' })).id
    ids.c = (await join(officerC, { name: 'Officer Head Office' })).id
    const dsa = await join(null, { name: 'Kitwe Agent', role: 'dsa', branchId: 'kitwe' })
    // An invited agent's code works once they are active.
    await (await getDb()).update(schema.users).set({ status: 'active' }).where(eq(schema.users.id, dsa.id))
    dsaCode = dsa.referralCode
    expect(dsaCode).toBeTruthy()
  })

  it('asks an agent for the customer’s code, or (switched off) their own confirmation', async () => {
    const agent = client(handler)
    await join(agent, { name: 'Fix Consent Agent', role: 'dsa', branchId: 'kitwe' })
    const assisted = async (extra) => {
      const email = `consent-${Math.random().toString(36).slice(2)}@example.com`
      const { token, body } = await prepareDraft(email)
      body.data.personalInfo.email = email
      await emailCode(kv, 'consent', email, '424242')
      return agent.post('/applications', { ...body, assisted: true, ...extra(body) }, { authorization: `Bearer ${token}` })
    }
    const methodOf = async (id) => (await caseOf(id)).consents.find((consent) => consent.type === 'data_processing').method

    // On (the default): the code is required, and recorded as the customer's.
    expect((await assisted(() => ({}))).body.code).toBe('consent_code_required')
    const withCode = await assisted(() => ({ consentCode: '424242' }))
    expect(withCode.status, JSON.stringify(withCode.body)).toBe(200)
    expect(await methodOf(withCode.body.id)).toBe('customer_code')

    // Off: no code, but the agent must confirm, and it is recorded as theirs.
    expect((await admin.put('/settings/customerOptions', { assistedConsentCode: false })).status).toBe(200)
    expect((await anonymous.get('/products')).body.assistedConsentCode).toBe(false)
    expect((await assisted(() => ({}))).body.code).toBe('agent_confirmation_required')
    const confirmed = await assisted((body) => ({ consents: { ...body.consents, agentConfirmed: true } }))
    expect(confirmed.status, JSON.stringify(confirmed.body)).toBe(200)
    expect(await methodOf(confirmed.body.id)).toBe('agent_confirmed')
    expect((await admin.put('/settings/customerOptions', { assistedConsentCode: true })).status).toBe(200)
  })

  it('gives a website case the branch the customer picked, or none', async () => {
    kitweCase = await submitted({ branchId: 'kitwe' })
    expect((await caseOf(kitweCase)).application.branchId).toBe('kitwe')
    openCase = await submitted()
    expect((await caseOf(openCase)).application.branchId).toBeNull()
  })

  it('refuses a retired or unknown branch, and files nothing', async () => {
    for (const branchId of ['retired-branch', 'nope']) {
      const before = await countRows()
      const response = await submit({ branchId })
      expect(response.status).toBe(400)
      expect(response.body.code ?? response.body.error).toBe('invalid_branch')
      expect(await countRows()).toBe(before)
    }
  })

  it('gives a referred case the referrer’s branch over the customer’s pick', async () => {
    const id = await submitted({ referralCode: dsaCode, branchId: 'lusaka-main' })
    expect((await caseOf(id)).application.branchId).toBe('kitwe')
  })

  it('shows a branch’s case to that branch and to staff with no branch, and 404s it elsewhere', async () => {
    const before = await officerA.get('/applications?pageSize=200')
    const dashboardBefore = (await officerA.get('/dashboard')).body
    const id = await submitted({ branchId: 'kitwe' })
    expect(await listed(officerB, id)).toBe(true)
    expect(await listed(officerC, id)).toBe(true)
    expect(await listed(admin, id)).toBe(true)
    const after = await officerA.get('/applications?pageSize=200')
    expect(after.body.applications.some((row) => row.id === id)).toBe(false)
    expect(after.body.statusCounts).toEqual(before.body.statusCounts)
    expect(after.body.total).toBe(before.body.total)
    expect((await officerA.get('/dashboard')).body.kpis.pipeline).toEqual(dashboardBefore.kpis.pipeline)
    expect((await officerA.get(`/applications/${id}`)).status).toBe(404)
    // The list and the case say which branch.
    const row = (await officerB.get('/applications?pageSize=200')).body.applications.find((entry) => entry.id === id)
    expect(row).toMatchObject({ branchId: 'kitwe', branchName: 'Kitwe' })
    expect((await officerB.get(`/applications/${id}`)).body.application).toMatchObject({ branchId: 'kitwe', branchName: 'Kitwe' })
  })

  it('shows an unbranched case to every branch', async () => {
    for (const who of [officerA, officerB, officerC, admin]) expect(await listed(who, openCase)).toBe(true)
    expect((await caseOf(openCase)).application.branchName).toBe('No branch')
  })

  it('does not claim on a note, nor for staff with no branch', async () => {
    const noted = await act(officerB, openCase, 'note', { message: 'Called the customer' })
    expect(noted.status, JSON.stringify(noted.body)).toBe(200)
    expect((await caseOf(openCase)).application.branchId).toBeNull()
    const started = await act(officerC, openCase, 'start_review')
    expect(started.status, JSON.stringify(started.body)).toBe(200)
    expect((await caseOf(openCase)).application.branchId).toBeNull()
  })

  it('claims an unbranched case for the branch that first acts on it', async () => {
    const id = await submitted()
    const started = await act(officerA, id, 'start_review')
    expect(started.status, JSON.stringify(started.body)).toBe(200)
    const { application, events } = await caseOf(id)
    expect(application.branchId).toBe('lusaka-main')
    expect(events.some((event) => event.message === 'Picked up by Lusaka Main')).toBe(true)
    expect((await officerB.get(`/applications/${id}`)).status).toBe(404)
    expect(await listed(officerB, id)).toBe(false)
    expect(await listed(officerC, id)).toBe(true)
  })

  it('lets only one of two branches acting at once win', async () => {
    const id = await submitted()
    const { version } = (await caseOf(id)).application
    const responses = await Promise.all([officerA, officerB].map((who) => who.post(`/applications/${id}/actions`, { action: 'start_review', version })))
    expect(responses.map((response) => response.status).sort()).toEqual([200, 409])
    const winner = responses[0].status === 200 ? 'lusaka-main' : 'kitwe'
    expect((await caseOf(id)).application.branchId).toBe(winner)
  })

  it('lets an admin move a case, logged and audited; not a loan officer', async () => {
    const id = await submitted({ branchId: 'kitwe' })
    expect((await officerA.put(`/applications/${id}/branch`, { branchId: 'lusaka-main' })).status).toBe(403)
    const moved = await admin.put(`/applications/${id}/branch`, { branchId: 'lusaka-main' })
    expect(moved.status, JSON.stringify(moved.body)).toBe(200)
    expect(moved.body.application).toMatchObject({ branchId: 'lusaka-main', branchName: 'Lusaka Main' })
    const me = (await admin.get('/auth/me')).body.user
    expect(moved.body.events.some((event) => event.message === `Moved to Lusaka Main by ${me.name}`)).toBe(true)
    expect(await listed(officerA, id)).toBe(true)
    expect(await listed(officerB, id)).toBe(false)
    const audit = await (await getDb()).select().from(schema.auditLog).where(eq(schema.auditLog.entityId, id))
    expect(audit.find((row) => row.action === 'application.branch')?.detail).toEqual({ from: 'kitwe', to: 'lusaka-main' })
    // Unknown branches are refused; null takes the branch off.
    expect((await admin.put(`/applications/${id}/branch`, { branchId: 'nope' })).status).toBe(400)
    const cleared = await admin.put(`/applications/${id}/branch`, { branchId: null })
    expect(cleared.status).toBe(200)
    expect(cleared.body.application.branchId).toBeNull()
    expect(cleared.body.events.some((event) => event.message === `Branch removed by ${me.name}`)).toBe(true)
  })

  it('filters by branch for staff with no branch only', async () => {
    const lusaka = await submitted()
    await (await getDb()).update(schema.applications).set({ branchId: 'lusaka-main' }).where(eq(schema.applications.id, lusaka))
    const kitweRows = (await officerC.get('/applications?pageSize=200&branch=kitwe')).body.applications
    expect(kitweRows.some((row) => row.id === kitweCase)).toBe(true)
    expect(kitweRows.every((row) => row.branchId === 'kitwe')).toBe(true)
    // A's own visibility always applies: the filter can't reach Kitwe, nor hide Lusaka.
    expect(await listed(officerA, kitweCase, '&branch=kitwe')).toBe(false)
    expect(await listed(officerA, lusaka, '&branch=kitwe')).toBe(true)
  })

  it('keeps a retired branch’s cases with its staff, under its name', async () => {
    await save([LUSAKA, { ...KITWE, active: false }, { id: 'retired-branch', name: 'Retired Branch', active: false }])
    expect(await listed(officerB, kitweCase)).toBe(true)
    expect((await officerB.get(`/applications/${kitweCase}`)).body.application.branchName).toBe('Kitwe')
    await save([LUSAKA, KITWE, { id: 'retired-branch', name: 'Retired Branch', active: false }])
  })

  it('keeps agent report figures to the viewer’s branch', async () => {
    const manager = client(handler)
    await join(manager, { name: 'Lusaka Manager', role: 'sales_manager', branchId: 'lusaka-main' })
    const agentOf = async (who) => (await who.get('/reports/agents?period=all')).body.agents.find((agent) => agent.name === 'Kitwe Agent')
    // The Kitwe agent's referral filed a Kitwe case (above): the admin counts it, Lusaka doesn't.
    expect((await agentOf(admin)).submitted).toBeGreaterThan(0)
    expect((await agentOf(admin)).open).toBeGreaterThan(0)
    const seen = await agentOf(manager)
    expect(seen.submitted).toBe(0)
    expect(seen.requested).toBe(0)
    expect(seen.open).toBe(0)
  })

  it('offers and assigns a branch’s case only to staff who can see it', async () => {
    const response = await admin.get(`/applications/${kitweCase}/assignees`)
    expect(response.status, JSON.stringify(response.body)).toBe(200)
    const offered = response.body.people.map((person) => person.id)
    expect(offered).toContain(ids.b)
    expect(offered).toContain(ids.c)
    expect(offered).not.toContain(ids.a)
    // An unbranched case: everyone eligible.
    const open = (await admin.get(`/applications/${openCase}/assignees`)).body.people.map((person) => person.id)
    expect(open).toEqual(expect.arrayContaining([ids.a, ids.b, ids.c]))
    const refused = await act(admin, kitweCase, 'assign', { officerId: ids.a })
    expect(refused.status).toBe(400)
    expect(refused.body.code ?? refused.body.error).toBe('invalid_officer')
    expect((await act(admin, kitweCase, 'assign', { officerId: ids.b })).status).toBe(200)
  })

  it('tells only staff who can see a new case about it', async () => {
    const id = await submitted({ branchId: 'kitwe' })
    await settleBackgroundTasks(10000)
    const told = async (who) => (await who.get('/notifications')).body.notifications.some((entry) => entry.applicationId === id && entry.type === 'new_application')
    expect(await told(officerB)).toBe(true)
    expect(await told(officerC)).toBe(true)
    expect(await told(officerA)).toBe(false)
    // An unbranched case: everyone, as before.
    const open = await submitted()
    await settleBackgroundTasks(10000)
    const toldOpen = async (who) => (await who.get('/notifications')).body.notifications.some((entry) => entry.applicationId === open && entry.type === 'new_application')
    for (const who of [officerA, officerB, officerC]) expect(await toldOpen(who)).toBe(true)
  })

  it('never lets an administrator claim a case, even one with a branch', async () => {
    const branchedAdmin = client(handler)
    await join(branchedAdmin, { name: 'Branch Admin', role: 'admin', branchId: 'kitwe' })
    const id = await submitted()
    const started = await act(branchedAdmin, id, 'start_review')
    expect(started.status, JSON.stringify(started.body)).toBe(200)
    expect((await caseOf(id)).application.branchId).toBeNull()
  })

  it('follows a staff member to their new branch', async () => {
    expect((await admin.patch(`/users/${ids.b}`, { branchId: 'lusaka-main' })).status).toBe(200)
    expect(await listed(officerB, kitweCase)).toBe(false)
    const lusaka = (await officerB.get('/applications?pageSize=200')).body.applications
    expect(lusaka.length).toBeGreaterThan(0)
    expect(lusaka.every((row) => row.branchId === null || row.branchId === 'lusaka-main')).toBe(true)
  })
})

/*
 * Final review fixes: nobody keeps (or hears about) a case they can't see, nobody widens
 * their own branch, drafts follow branches, and only an administrator edits the list.
 */
describe('branch review fixes', () => {
  const lusakaOfficer = client(handler)
  const kitweOfficer = client(handler)
  const lusakaManager = client(handler)
  const headManager = client(handler) // no branch
  const ids = {}
  let kitweAgent

  const join = async (who, extra) => {
    const created = await admin.post('/users', staff(extra))
    expect(created.status, JSON.stringify(created.body)).toBeLessThan(300)
    if (who) {
      const token = decodeURIComponent(created.body.inviteUrl.split('token=')[1])
      const set = await who.post('/auth/password/set', { token, password: 'branch-officer-pass-1' })
      expect(set.status, JSON.stringify(set.body)).toBe(200)
    }
    return created.body.user
  }
  const submitted = async (extra = {}, email = `fix-${Math.random().toString(36).slice(2)}@example.com`) => {
    const { token, body } = await prepareDraft(email)
    body.data.personalInfo.email = email
    const response = await applicant.post('/applications', { ...body, ...extra }, { authorization: `Bearer ${token}` })
    expect(response.status, JSON.stringify(response.body)).toBe(200)
    return response.body.id
  }
  const caseOf = async (id) => (await admin.get(`/applications/${id}`)).body
  const act = async (who, id, action, extra = {}) => {
    const { version } = (await caseOf(id)).application
    return who.post(`/applications/${id}/actions`, { action, version, ...extra })
  }
  const setCase = async (id, values) => (await getDb()).update(schema.applications).set(values).where(eq(schema.applications.id, id))

  beforeAll(async () => {
    await save([LUSAKA, KITWE])
    ids.lusaka = (await join(lusakaOfficer, { name: 'Fix Officer Lusaka', branchId: 'lusaka-main' })).id
    ids.kitwe = (await join(kitweOfficer, { name: 'Fix Officer Kitwe', branchId: 'kitwe' })).id
    ids.lusakaManager = (await join(lusakaManager, { name: 'Fix Manager Lusaka', role: 'sales_manager', branchId: 'lusaka-main' })).id
    ids.headManager = (await join(headManager, { name: 'Fix Manager Head Office', role: 'sales_manager' })).id
    kitweAgent = await join(null, { name: 'Fix Kitwe Agent', role: 'dsa', branchId: 'kitwe' })
  })

  it('refuses a branch user with users.manage changing their own branch, but saves an unchanged one', async () => {
    const role = await admin.post('/roles', { label: 'Branch team admin', scope: 'all', permissions: ['users.view', 'users.manage'] })
    expect(role.status, JSON.stringify(role.body)).toBe(200)
    const delegate = client(handler)
    const me = await join(delegate, { name: 'Branch Delegate', role: role.body.role.key, branchId: 'kitwe' })
    for (const branchId of [null, '', 'lusaka-main']) {
      const refused = await delegate.patch(`/users/${me.id}`, { branchId })
      expect(refused.status).toBe(400)
      expect(refused.body.code).toBe('self_change')
    }
    // The Team dialog sends the branch on every save: the same one goes through.
    const saved = await delegate.patch(`/users/${me.id}`, { name: 'Branch Delegate Renamed', branchId: 'kitwe' })
    expect(saved.status, JSON.stringify(saved.body)).toBe(200)
    expect(saved.body.user).toMatchObject({ name: 'Branch Delegate Renamed', branchId: 'kitwe' })
    // An administrator may still move them, and themselves.
    expect((await admin.patch(`/users/${me.id}`, { branchId: null })).body.user.branchId).toBeNull()
  })

  it('unassigns someone who can’t see the branch a case moves to, and keeps someone who can', async () => {
    const id = await submitted({ branchId: 'kitwe' })
    await setCase(id, { assignedOfficer: ids.kitwe, stateAssignee: ids.kitwe, assignedRm: ids.headManager })
    const moved = await admin.put(`/applications/${id}/branch`, { branchId: 'lusaka-main' })
    expect(moved.status, JSON.stringify(moved.body)).toBe(200)
    expect(moved.body.application).toMatchObject({ branchId: 'lusaka-main', assignedOfficer: null, stateAssignee: null, assignedRm: ids.headManager })
    expect(moved.body.unassigned).toEqual(['Fix Officer Kitwe'])
    expect(moved.body.events.some((event) => event.type === 'branch' && event.message.includes('Unassigned Fix Officer Kitwe'))).toBe(true)
    // Someone at the new branch keeps it.
    await setCase(id, { assignedOfficer: ids.lusaka, stateAssignee: ids.lusaka })
    const back = await admin.put(`/applications/${id}/branch`, { branchId: null })
    expect(back.body.application).toMatchObject({ assignedOfficer: ids.lusaka, stateAssignee: ids.lusaka })
    expect(back.body.unassigned).toEqual([])
  })

  it('refuses a move on a stale version', async () => {
    const id = await submitted({ branchId: 'kitwe' })
    // Another change lands between reading the case and writing the move.
    const db = await getDb()
    const original = db.transaction.bind(db)
    const spy = vi.spyOn(db, 'transaction').mockImplementationOnce(async (fn) => {
      await db.update(schema.applications).set({ version: 999 }).where(eq(schema.applications.id, id))
      return original(fn)
    })
    const moved = await admin.put(`/applications/${id}/branch`, { branchId: 'lusaka-main' })
    spy.mockRestore()
    expect(moved.status).toBe(409)
    expect(moved.body.code ?? moved.body.error).toBe('stale')
    expect((await caseOf(id)).application.branchId).toBe('kitwe')
  })

  it('unassigns the open cases a staff member can no longer see after a Team branch change', async () => {
    const mover = await join(null, { name: 'Fix Mover', branchId: 'kitwe' })
    const kitweOne = await submitted({ branchId: 'kitwe' })
    const open = await submitted()
    await setCase(kitweOne, { assignedOfficer: mover.id, stateAssignee: mover.id })
    await setCase(open, { assignedOfficer: mover.id })
    expect((await admin.patch(`/users/${mover.id}`, { branchId: 'lusaka-main' })).status).toBe(200)
    const lost = await caseOf(kitweOne)
    expect(lost.application).toMatchObject({ assignedOfficer: null, stateAssignee: null })
    expect(lost.events.some((event) => event.type === 'assignment' && event.message.startsWith('Unassigned from Fix Mover'))).toBe(true)
    // An unbranched case is still theirs to see, so it stays.
    expect((await caseOf(open)).application.assignedOfficer).toBe(mover.id)
  })

  it('claims an unbranched case for the branch of the officer an admin assigns it to', async () => {
    const id = await submitted()
    const assigned = await act(admin, id, 'assign', { officerId: ids.kitwe })
    expect(assigned.status, JSON.stringify(assigned.body)).toBe(200)
    const { application, events } = await caseOf(id)
    expect(application).toMatchObject({ branchId: 'kitwe', assignedOfficer: ids.kitwe })
    expect(events.some((event) => event.message === 'Picked up by Kitwe')).toBe(true)
    expect((await lusakaOfficer.get(`/applications/${id}`)).status).toBe(404)
  })

  it('doesn’t tell a follower at another branch that the customer replied', async () => {
    const email = `fix-reply-${Math.random().toString(36).slice(2)}@example.com`
    const id = await submitted({ branchId: 'kitwe' }, email)
    expect((await act(kitweOfficer, id, 'start_review')).status).toBe(200)
    expect((await act(kitweOfficer, id, 'request_info', { message: 'Please send a clearer NRC copy.' })).status).toBe(200)
    // Left assigned to someone at another branch (as before these fixes).
    await setCase(id, { assignedOfficer: ids.lusaka, assignedRm: ids.lusakaManager })
    const customer = client(handler)
    await emailCode(kv, 'login', email, '111222')
    await customer.post('/auth/customer', { email, code: '111222' })
    expect((await customer.post(`/me/applications/${id}/respond`, { message: 'Attached a new scan.' })).status).toBe(200)
    await settleBackgroundTasks(10000)
    const told = async (who) => (await who.get('/notifications')).body.notifications.some((entry) => entry.applicationId === id && entry.type === 'customer_replied')
    expect(await told(lusakaOfficer)).toBe(false)
    expect(await told(lusakaManager)).toBe(false)
  })

  it('keeps a Kitwe agent’s draft from Lusaka staff, not from staff with no branch', async () => {
    const id = crypto.randomUUID()
    const email = `fix-draft-${Math.random().toString(36).slice(2)}@example.com`
    await kv.set(`draft:${email}`, { id, loanType: 'personal', personalData: {}, savedAt: Date.now() })
    await (await getDb())
      .insert(schema.applicationDrafts)
      .values({ id, email, loanType: 'personal', sourcedBy: kitweAgent.id, startedByStaff: true, channel: 'assisted', expiresAt: new Date(Date.now() + 86400000) })
    const listedTo = async (who) => (await who.get('/drafts')).body.drafts.some((draft) => draft.id === id)
    expect(await listedTo(lusakaManager)).toBe(false)
    expect((await lusakaManager.get(`/drafts/${id}`)).status).toBe(404)
    expect(await listedTo(headManager)).toBe(true)
    expect((await headManager.get(`/drafts/${id}`)).status).toBe(200)
    // And the agent report's drafts figure follows suit.
    const agentOf = async (who) => (await who.get('/reports/agents?period=all')).body.agents.find((agent) => agent.name === 'Fix Kitwe Agent')
    expect((await agentOf(headManager))?.drafts).toBeGreaterThan(0)
    expect((await agentOf(lusakaManager))?.drafts ?? 0).toBe(0)
  })

  it('lets only an administrator change the branches', async () => {
    const role = await admin.post('/roles', { label: 'Settings keeper', scope: 'all', permissions: ['settings.manage'] })
    expect(role.status, JSON.stringify(role.body)).toBe(200)
    const keeper = client(handler)
    await join(keeper, { name: 'Settings Keeper', role: role.body.role.key })
    const refused = await keeper.put('/settings/branches', { list: [LUSAKA, KITWE, { id: 'extra', name: 'Extra', active: true }] })
    expect(refused.status).toBe(403)
    expect((await admin.get('/settings')).body.settings.branches.list.map((branch) => branch.id)).toEqual(['lusaka-main', 'kitwe'])
  })

  it('lets a branch go once only disabled staff are left on it', async () => {
    await save([LUSAKA, KITWE, { id: 'closing', name: 'Closing', active: true }])
    const leaver = await join(null, { name: 'Fix Leaver', branchId: 'closing' })
    expect((await save([LUSAKA, KITWE])).status).toBe(400)
    expect((await admin.patch(`/users/${leaver.id}`, { status: 'disabled' })).status).toBe(200)
    expect((await save([LUSAKA, KITWE])).status).toBe(200)
  })

  it('says which branch a draft staff started will file to, so the customer isn’t asked', async () => {
    await save([LUSAKA, KITWE])
    const { filingBranchOf } = await import('../api/_lib/branches.js')
    const kitweAgent = await join(client(handler), { name: 'Fix Draft Starter', branchId: 'kitwe' })
    const unbranched = await join(client(handler), { name: 'Fix Unbranched Starter' })
    expect(await filingBranchOf({ attribution: { startedByStaff: true, sourcedBy: kitweAgent.id } })).toEqual({ id: 'kitwe', name: 'Kitwe' })
    // A referral (not started by staff), staff with no branch, and a customer's own draft: theirs to pick.
    expect(await filingBranchOf({ attribution: { startedByStaff: false, sourcedBy: kitweAgent.id } })).toBeNull()
    expect(await filingBranchOf({ attribution: { startedByStaff: true, sourcedBy: unbranched.id } })).toBeNull()
    expect(await filingBranchOf({})).toBeNull()
    // And the draft API hands it to the form.
    const email = `fix-filing-${Math.random().toString(36).slice(2)}@example.com`
    await kv.set(`draft:${email}`, { id: crypto.randomUUID(), loanType: 'personal', personalData: {}, savedAt: Date.now(), attribution: { startedByStaff: true, sourcedBy: kitweAgent.id } })
    await kv.set('draftToken:fix-filing-token', email)
    const { default: draftHandler } = await import('../api/draft/index.js')
    const read = await client(draftHandler).get('/draft', { authorization: 'Bearer fix-filing-token' })
    expect(read.status, JSON.stringify(read.body)).toBe(200)
    expect(read.body.filingBranch).toEqual({ id: 'kitwe', name: 'Kitwe' })
  })
})
