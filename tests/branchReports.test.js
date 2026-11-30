import { beforeAll, describe, expect, it, vi } from 'vitest'
import { createMemoryKv, client, draftPreparer } from './helpers.js'

const kv = createMemoryKv()
vi.mock('../api/_lib/kv.js', () => ({ default: kv }))

const { default: handler } = await import('../api/v1/[...path].js')
const { putBlob } = await import('../api/_lib/blob.js')
const { getDb, schema } = await import('../api/_lib/db/client.js')
const { eq } = await import('drizzle-orm')

/*
 * Branch performance (GET /reports/branches, /reports/branches/:id): administrators only,
 * counting every case at a branch whoever brought it in, each figure by its own date.
 */

const prepareDraft = draftPreparer(kv, putBlob)
const admin = client(handler)
const applicant = client(handler)

const LUSAKA = { id: 'lusaka-main', name: 'Lusaka Main', town: 'Lusaka', phone: '0211 000000', active: true }
const KITWE = { id: 'kitwe', name: 'Kitwe', town: 'Kitwe', phone: '', active: true }
const NDOLA = { id: 'ndola', name: 'Ndola', town: '', phone: '', active: true }

const invitee = async (name, role, extra = {}) => {
  const email = `${name.toLowerCase().replace(/\W+/g, '.')}-${Math.random().toString(36).slice(2, 7)}@example.com`
  const invite = await admin.post('/users', { name, email, role, ...extra })
  expect(invite.status, JSON.stringify(invite.body)).toBe(200)
  const person = client(handler)
  const token = decodeURIComponent(invite.body.inviteUrl.split('token=')[1])
  await person.post('/auth/password/set', { token, password: `${email}-password` })
  return { person, id: invite.body.user.id }
}

const submit = async (extra = {}) => {
  const email = `branch-report-${Math.random().toString(36).slice(2)}@example.com`
  const { token, body } = await prepareDraft(email)
  body.data.personalInfo.email = email
  const response = await applicant.post('/applications', { ...body, ...extra }, { authorization: `Bearer ${token}` })
  expect(response.status, JSON.stringify(response.body)).toBe(200)
  return response.body.id
}

const list = async (who = admin, period = '30') => who.get(`/reports/branches?period=${period}`)
const detail = async (id, who = admin, period = '30') => who.get(`/reports/branches/${id}?period=${period}`)
const rowFor = (body, id) => body.branches.find((branch) => branch.id === id)

let officer
let lusakaAgent
let paid
let declined
let unbranched

beforeAll(async () => {
  await admin.post('/auth/demo', { role: 'admin' })
  expect((await admin.put('/settings/branches', { list: [LUSAKA, KITWE, NDOLA] })).status).toBe(200)
  officer = await invitee('Kitwe Officer', 'loan_officer', { branchId: 'kitwe' })
  lusakaAgent = await invitee('Lusaka Agent', 'dsa', { branchId: 'lusaka-main' })
  await invitee('Gone Officer', 'loan_officer', { branchId: 'kitwe' }).then(({ id }) =>
    getDb().then((db) => db.update(schema.users).set({ status: 'deleted' }).where(eq(schema.users.id, id)))
  )

  // Kitwe: one from the website (customer picked it), two more to decide.
  await submit({ branchId: 'kitwe' })
  paid = await submit({ branchId: 'kitwe' })
  declined = await submit({ branchId: 'kitwe' })
  // Lusaka: brought in by its agent, whatever the customer picked.
  const code = (await lusakaAgent.person.get('/auth/me')).body.user.referralCode
  await submit({ referralCode: code, branchId: 'kitwe' })
  unbranched = await submit()

  const db = await getDb()
  const yesterday = new Date(Date.now() - 86400000)
  await db.update(schema.applications).set({ status: 'disbursed', decidedAt: yesterday, approvedAmount: 4000 }).where(eq(schema.applications.id, paid))
  const { addEvent } = await import('../api/_lib/applications.js')
  await addEvent(db, { applicationId: paid, actor: null, type: 'status', toStatus: 'disbursed', message: 'Paid out' })
  await db.update(schema.applications).set({ status: 'declined', decidedAt: yesterday }).where(eq(schema.applications.id, declined))
})

describe('branch performance', () => {
  it('refuses anyone but an administrator', async () => {
    expect((await list(officer.person)).status).toBe(403)
    expect((await detail('kitwe', officer.person)).status).toBe(403)
  })

  it('counts a branch’s cases whoever brought them in', async () => {
    const { status, body } = await list()
    expect(status, JSON.stringify(body)).toBe(200)
    expect(rowFor(body, 'kitwe')).toMatchObject({ name: 'Kitwe', submitted: 3, staff: 1, active: true })
    expect(rowFor(body, 'lusaka-main')).toMatchObject({ submitted: 1, staff: 1 })
    expect(rowFor(body, 'none')).toMatchObject({ name: 'No branch', submitted: 1 })
    expect(body.branches.map((branch) => branch.id)).toEqual(['lusaka-main', 'kitwe', 'ndola', 'none'])
  })

  it('counts approvals and payouts by their own dates', async () => {
    const kitwe = rowFor((await list()).body, 'kitwe')
    expect(kitwe).toMatchObject({ approved: 1, declined: 1, disbursed: 1, disbursedValue: 4000, approvalRate: 0.5, open: 1 })
    expect(kitwe.openValue).toBeGreaterThan(0)
    expect((await list()).body.totals).toMatchObject({ submitted: 5, disbursed: 1, disbursedValue: 4000, staff: 2, open: 3, approvalRate: 0.5 })
    expect((await list()).body.totals.drafts).toBeUndefined()
  })

  it('keeps a branch with nothing in the period, with zeros and no rate', async () => {
    expect(rowFor((await list()).body, 'ndola')).toMatchObject({ submitted: 0, open: 0, staff: 0, approvalRate: null })
  })

  it('lists a branch’s staff by role, without deleted staff', async () => {
    const { status, body } = await detail('kitwe')
    expect(status, JSON.stringify(body)).toBe(200)
    expect(body.branch).toMatchObject({ id: 'kitwe', name: 'Kitwe', town: 'Kitwe', active: true })
    expect(body.staff.map((person) => person.name)).toEqual(['Kitwe Officer'])
    expect(body.staff[0]).toMatchObject({ role: 'loan_officer', status: 'active' })
    expect(body.staff[0].roleLabel).toBeTruthy()
    expect(body.figures).toMatchObject({ submitted: 3, approved: 1, disbursed: 1 })
  })

  it('shows open cases by stage', async () => {
    const { body } = await detail('kitwe')
    expect(body.stages.reduce((total, stage) => total + stage.count, 0)).toBe(1)
    expect(body.stages.every((stage) => stage.count > 0 && stage.label)).toBe(true)
    const none = await detail('none')
    expect(none.status).toBe(200)
    expect(none.body.branch).toMatchObject({ id: 'none', name: 'No branch' })
    expect(none.body.figures.submitted).toBe(1)
    expect(unbranched).toBeTruthy()
  })

  it('404s an unknown or malformed branch id, and 400s a bad period', async () => {
    expect((await detail('nowhere')).status).toBe(404)
    expect((await detail('Bad Id!')).status).toBe(404)
    expect((await list(admin, 'forever')).status).toBe(400)
    expect((await detail('kitwe', admin, 'forever')).status).toBe(400)
  })
})
