import { expect, test } from '@playwright/test'
import { signInAs } from './helpers.js'

/**
 * A native drag and drop the way a hand does it: a few small moves to start the drag, then
 * several over the target, which Chromium needs before it accepts the drop.
 */
const drag = async (page, source, target) => {
  const from = await source.boundingBox()
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2)
  await page.mouse.down()
  for (let step = 1; step <= 5; step += 1) await page.mouse.move(from.x + from.width / 2 + step * 4, from.y + from.height / 2 + step * 4)
  const to = await target.boundingBox()
  await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 8 })
  for (let step = 1; step <= 3; step += 1) await page.mouse.move(to.x + to.width / 2 + step, to.y + to.height / 2 + step)
  await page.mouse.up()
}


/*
 * The Workflow editor. Last of the browser tests on purpose: publishing from the editor
 * ends the workflow's link to Settings → Stages, which earlier tests rely on. Names are typed
 * as people type them and kept in capitals, as everything typed is (shared/lib/upperCaseInput.js).
 */

test('an admin builds the workflow in the editor, and cases follow it', async ({ page, browser }) => {
  // Tall enough that every card is on screen: a drag can't scroll the page as it goes.
  await page.setViewportSize({ width: 1440, height: 2200 })
  await signInAs(page, 'Administrator')
  await page.request.post('/api/v1/demo/seed', { data: { count: 20 } })
  await page.goto('/admin/workflow')
  await expect(page.getByRole('heading', { name: 'Loan application workflow' })).toBeVisible()

  // A new state, set up in its panel: who works on it and where it sends cases.
  await page.getByRole('button', { name: 'Add state' }).click()
  const panel = page.getByRole('dialog')
  await panel.getByLabel('Name', { exact: true }).fill('Credit check')
  await panel.getByLabel('Sales manager').check()
  await panel.getByLabel('Show as a step on the case').check()
  await panel.getByRole('button', { name: 'Add an action' }).click()
  await panel.getByLabel('Action name').fill('Send to approval')
  await panel.getByLabel('Goes to').selectOption({ label: 'Underwriting: approval' })
  await page.keyboard.press('Escape')
  await expect(panel).toBeHidden()

  // Dragging its grip puts it before "Underwriting: approval".
  await drag(page, page.locator('article[aria-label="CREDIT CHECK"] [title="Drag to reorder"]'), page.locator('article[aria-label="Underwriting: approval"]'))
  const order = await page.locator('article h3').allTextContents()
  expect(order.indexOf('CREDIT CHECK')).toBe(order.indexOf('Underwriting: approval') - 1)

  // The credit decision now recommends to the credit check.
  await page.getByRole('button', { name: 'Edit Credit decision', exact: true }).click()
  await panel.getByLabel('Goes to').selectOption({ label: 'CREDIT CHECK' })
  await page.keyboard.press('Escape')
  await expect(panel).toBeHidden()

  // Dragging the + onto "Declined" gives underwriting a Reject.
  await drag(page, page.getByRole('button', { name: 'Add an action to CREDIT CHECK' }), page.locator('article[aria-label="Declined"]'))
  await expect(page.locator('article[aria-label="CREDIT CHECK"]').getByRole('button', { name: /Reject/ })).toBeVisible()

  await page.getByRole('tab', { name: 'Tree preview' }).click()
  await expect(page.getByText('SEND TO APPROVAL')).toBeVisible()
  await page.screenshot({ path: 'test-results/workflow-tree.png', fullPage: true })
  await page.getByRole('tab', { name: 'Flow' }).click()
  await page.screenshot({ path: 'test-results/workflow-flow.png', fullPage: true })

  await page.getByRole('button', { name: 'Save workflow' }).click()
  await expect(page.getByText(/Workflow published/)).toBeVisible()

  // Open cases move to the new version where their state still exists.
  await page.getByRole('button', { name: /Move them to version/ }).click()
  await expect(page.getByText(/cases? moved/)).toBeVisible()

  await page.goto('/admin/pipeline')
  await expect(page.getByRole('heading', { name: 'CREDIT CHECK' })).toBeVisible()

  // An officer takes a new case through Appraisal (the terms) and Underwriting (the documents)
  // and recommends it at the credit decision; it goes to the sales managers' queue.
  const officer = await browser.newPage()
  await signInAs(officer, 'Loan officer')
  const { applications } = await (await officer.request.get('/api/v1/applications?status=submitted&pageSize=50')).json()
  const target = applications[0]
  const caseOf = async () => (await officer.request.get(`/api/v1/applications/${target.id}`)).json()
  const act = async (data) => {
    const { application } = await caseOf()
    const response = await officer.request.post(`/api/v1/applications/${target.id}/actions`, { data: { ...data, version: application.version } })
    expect(response.ok(), await response.text()).toBe(true)
  }
  await act({ action: 'start_review' })
  await act({ action: 'save_terms' })
  await act({ action: 'transition', actionId: 'appraised' })
  const { workflow: underwriting } = await caseOf()
  expect(underwriting.state.work).toBe('underwriting')
  for (const document of underwriting.state.underwriting.documents) {
    const verified = await officer.request.post(`/api/v1/applications/${target.id}/verifications`, { data: { target: 'document', id: document.id, status: 'verified' } })
    expect(verified.ok(), await verified.text()).toBe(true)
  }
  await act({ action: 'transition', actionId: 'underwritten' })
  await act({ action: 'transition', actionId: 'recommend', verdict: 'approve', rationale: 'Affordable' })

  const manager = await browser.newPage()
  await signInAs(manager, 'Sales manager')
  await manager.goto('/admin/applications?assigned=queue')
  await manager.locator('tbody tr', { hasText: target.reference }).locator('a').first().click()
  await expect(manager.getByText('CREDIT CHECK').first()).toBeVisible()
  await manager.getByRole('button', { name: 'Take the case' }).click()
  await expect(manager.getByText('The case is yours at this stage')).toBeVisible()
  // A recorded step: the case says what's next, which opens the Workflow tab where its Stages panel marks it done.
  await manager.getByRole('button', { name: 'Next: CREDIT CHECK' }).click()
  await manager.getByRole('button', { name: 'Mark as done' }).click()
  await manager.getByRole('dialog').getByRole('button', { name: 'Mark as done' }).click()
  await expect(manager.getByText('CREDIT CHECK done')).toBeVisible()
  await expect(manager.getByText('Underwriting').first()).toBeVisible()
})

test('in the list view, an admin drags a step into the path and turns another off', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 2200 })
  await signInAs(page, 'Administrator')
  await page.goto('/admin/workflow')
  await page.getByRole('tab', { name: 'List' }).click()
  const steps = page.getByRole('region', { name: 'Steps' })
  const row = (name) => steps.locator(`li[aria-label="${name}"]`)

  // A new step lands at the end, unconnected; dragged above Credit check, it joins the path.
  await page.getByRole('button', { name: 'Add state' }).click()
  const panel = page.getByRole('dialog')
  await panel.getByLabel('Name', { exact: true }).fill('Compliance')
  await page.keyboard.press('Escape')
  await expect(panel).toBeHidden()
  await expect(page.getByText('“COMPLIANCE” can’t be reached from the start.')).toBeVisible()
  const target = row('CREDIT CHECK')
  const box = await target.boundingBox()
  // The top quarter of the row: dropped before it.
  await drag(page, row('COMPLIANCE').locator('[title="Drag to move"]'), { boundingBox: async () => ({ ...box, height: box.height / 2 }) })
  const order = await steps.locator('li h3').allTextContents()
  expect(order.indexOf('COMPLIANCE')).toBe(order.indexOf('CREDIT CHECK') - 1)
  await expect(row('Credit decision')).toContainText(/Recommend\s*COMPLIANCE/)
  await expect(row('COMPLIANCE')).toContainText(/Recommend\s*CREDIT CHECK/)
  await expect(page.getByText(/things? needs? fixing/)).toBeHidden()

  // Credit check off: cases pass straight through, and it keeps its setup.
  await page.getByRole('switch', { name: 'Disable CREDIT CHECK' }).click()
  await expect(row('CREDIT CHECK')).toContainText('Off: cases pass straight through to “Underwriting: approval”')
  await page.getByRole('tab', { name: 'Flow' }).click()
  await expect(page.locator('article[aria-label="CREDIT CHECK"]')).toContainText('Off: cases pass straight through')
  await page.screenshot({ path: 'test-results/workflow-list-flow.png', fullPage: true })
  await page.getByRole('tab', { name: 'List' }).click()
  await page.screenshot({ path: 'test-results/workflow-list.png', fullPage: true })

  await page.getByRole('button', { name: 'Save workflow' }).click()
  await expect(page.getByText(/Workflow published/)).toBeVisible()
  const { current } = await (await page.request.get('/api/v1/workflow')).json()
  expect(current.states.find((state) => state.label === 'CREDIT CHECK')).toMatchObject({ disabled: true, roles: ['sales_manager'] })
})
