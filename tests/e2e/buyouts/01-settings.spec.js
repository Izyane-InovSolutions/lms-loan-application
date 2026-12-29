import { edge, expect, nodeAnswers, one, sql, test } from './office.js'

/*
 * The credit department's rules and the switch, on Settings → Lending → Buyouts and clearance: written by one
 * administrator, approved by another, and switched on only once the server has checked the whole set-up.
 */

const readiness = (page, label) => page.getByRole('listitem').filter({ hasText: label })
const giveReason = async (page, button, why) => {
  await page.locator('#policy-reason').fill(why)
  await page.getByRole('dialog').getByRole('button', { name: button, exact: true }).click()
}

test.describe.configure({ mode: 'serial' })

test('rules take two administrators, and only then can they be switched on', async ({ office }) => {
  const { current } = await office.call('admin', 'GET', '/settings/loanPurposes')
  const admin = await office.page('admin')
  await admin.goto('/admin/settings?tab=buyouts')
  await expect(admin.getByRole('heading', { name: 'Rules', exact: true })).toBeVisible()

  if (!current?.decidedByName) {
    await expect(admin.getByText('The starting values below were never approved by anybody.')).toBeVisible()
    await admin.getByRole('button', { name: 'Check if it can be switched on' }).click()
    await expect(admin.getByText('It can’t be switched on yet.')).toBeVisible()
    await expect(readiness(admin, 'The rules are approved')).toContainText('failed')
    await expect(admin.getByRole('button', { name: 'Switch on', exact: true })).toBeHidden()
    // Nor past the page: the server answers the same.
    const { status, body } = await office.ask('admin', 'POST', '/settings/loanPurposes/activation', { enabled: true, note: 'Trying anyway' })
    expect([status, body.code]).toEqual([409, 'not_ready'])
  }

  // A change, written and noted.
  await admin.getByRole('button', { name: 'Limits and quotations' }).click()
  const allowance = admin.getByLabel('Most a buyout without a top-up may leave over')
  const wanted = (await allowance.inputValue()) === '150' ? '160' : '150'
  await allowance.fill(wanted)
  await admin.locator('#policy-note').fill('Asked for by the made-up credit department')
  await admin.getByRole('button', { name: 'Save as draft' }).click()
  await expect(admin.getByText('You wrote this, so somebody else who manages settings has to approve it.')).toBeVisible()
  await expect(admin.getByRole('button', { name: 'Approve', exact: true })).toBeHidden()
  const draft = await one("SELECT version, policy FROM loan_policy_versions WHERE status='draft'")
  const own = await office.ask('admin', 'POST', `/settings/loanPurposes/versions/${draft.version}/decision`, { decision: 'approve', note: 'My own rules' })
  expect([own.status, own.body.code]).toEqual([403, 'four_eyes'])

  // Somebody else sees what it changes, and approves it.
  const director = await office.page('director')
  await director.goto('/admin/settings?tab=buyouts')
  await expect(director.getByRole('row', { name: /Most a buyout without a top-up may leave over/ })).toContainText(`K${wanted}`)
  await director.getByRole('button', { name: 'Approve', exact: true }).click()
  await giveReason(director, 'Approve', 'Authorised for these tests only')
  await expect(director.getByText(`Version ${draft.version} of the rules is in force`)).toBeVisible()
  expect((await one('SELECT status, decided_by_name FROM loan_policy_versions WHERE version=$1', [draft.version]))).toEqual({ status: 'current', decided_by_name: 'Derek Director' })

  if (!(await director.getByRole('button', { name: 'Switch off' }).isVisible())) {
    await director.getByRole('button', { name: 'Check if it can be switched on' }).click()
    await expect(director.getByText('It can be switched on.')).toBeVisible()
    await director.getByRole('button', { name: 'Switch on', exact: true }).click()
    await giveReason(director, 'Switch on', 'Disposable stack')
  }
  await expect(director.getByRole('heading', { name: 'Switched on' })).toBeVisible()
  const kept = (await sql("SELECT action FROM audit_log WHERE entity_id='loanPurposes' ORDER BY id")).map(({ action }) => action)
  expect(kept).toEqual(expect.arrayContaining(['settings.loan_policy_drafted', 'settings.loan_purposes_on']))
})

// Scenario 20.
test('it can’t be switched on while Node still answers a route that moves applications', async ({ office, applicant }) => {
  await office.switchedOn()
  const admin = await office.page('admin')
  await admin.goto('/admin/settings?tab=buyouts')
  await admin.getByRole('button', { name: 'Switch off' }).click()
  await giveReason(admin, 'Switch off', 'To try the checks again')
  await expect(admin.getByRole('heading', { name: 'Switched off' })).toBeVisible()

  try {
    await nodeAnswers(['/api/v1/applications/:id/actions'])
    const before = (await edge()).answered.node
    await admin.getByRole('button', { name: 'Check if it can be switched on' }).click()
    await expect(admin.getByText('It can’t be switched on yet.')).toBeVisible()
    await expect(readiness(admin, 'Every route is served by this backend')).toContainText('/api/v1/applications/:id/actions')
    expect((await edge()).answered.node).toBeGreaterThan(before)
    await expect(admin.getByRole('button', { name: 'Switch on', exact: true })).toBeHidden()
    const forced = await office.ask('admin', 'POST', '/settings/loanPurposes/activation', { enabled: true, note: 'Trying anyway' })
    expect([forced.status, forced.body.code]).toEqual([409, 'not_ready'])

    // With Node answering for the whole API, the application form is the ordinary one and settings has no such tab.
    await nodeAnswers(['/api'])
    await applicant.goto('/apply/personal/loan-type')
    const purposes = await applicant.request.get('/api/v1/loan-purposes')
    expect(purposes.status()).toBe(404)
    await expect(applicant.getByText('What is this loan for?')).toBeHidden()
  } finally {
    await nodeAnswers()
  }

  await admin.getByRole('button', { name: 'Check again' }).click()
  await expect(admin.getByText('It can be switched on.')).toBeVisible()
  await admin.getByRole('button', { name: 'Switch on', exact: true }).click()
  await giveReason(admin, 'Switch on', 'Every route is back with this backend')
  await expect(admin.getByRole('heading', { name: 'Switched on' })).toBeVisible()
})
