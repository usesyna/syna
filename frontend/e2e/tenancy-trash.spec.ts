import { expect, test, type WebSocketRoute } from '@playwright/test'
import { createWorkspace, signInAdmin } from './support'

test('an owner moves a project and workspace to the trash and restores them', async ({ page }) => {
  await signInAdmin(page.request)
  const workspace = await createWorkspace(page.request, 'Trash Exercise', 'trash-exercise')
  const created = await page.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: { name: 'Release Notes', default_level_rank: 10 },
  })
  expect(created.ok()).toBe(true)
  const project = await created.json()
  const projectPath = `/w/trash-exercise/p/${project.slug}`

  await page.goto(projectPath)
  await page.getByRole('button', { name: 'Project actions' }).click()
  await page.getByRole('menuitem', { name: 'Delete project…' }).click()
  const dialog = page.getByRole('dialog', { name: 'Delete Release Notes?' })
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toBeHidden()

  await page.goto(`/settings/w/${workspace.slug}/p/${project.slug}?open=project.delete`)
  await page
    .locator('[data-line="project.delete"]')
    .getByRole('button', { name: 'Delete', exact: true })
    .click()
  const moveProject = dialog.getByRole('button', { name: 'Move to trash' })
  const name = dialog.getByRole('textbox', { name: 'Type Release Notes to confirm' })
  await expect(dialog.getByRole('button', { name: 'Export first' })).toBeVisible()
  await name.fill('release notes')
  await expect(moveProject).toBeDisabled()
  await name.fill('Release Notes')
  await moveProject.click()
  await expect(page).toHaveURL(/\/settings\/trash$/)
  await expect(page.getByText('30 days left', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Restore Release Notes' }).click()
  await expect(page.getByRole('heading', { name: 'Release Notes' })).toHaveCount(0)
  await page.goto(projectPath)
  await expect(page.getByRole('heading', { name: 'Release Notes', exact: true })).toBeVisible()

  await page.goto('/settings/w/trash-exercise/general?open=ws.delete')
  await page
    .locator('[data-line="ws.delete"]')
    .getByRole('button', { name: 'Delete', exact: true })
    .click()
  const leaving = page.getByRole('dialog', { name: 'Delete Trash Exercise?' })
  // What goes with it, a copy to keep, and the name typed to confirm.
  await expect(leaving.getByRole('listitem').filter({ hasText: 'project' })).toBeVisible()
  await expect(leaving.getByRole('button', { name: 'Prepare the zip file' })).toBeVisible()
  const moveWorkspace = leaving.getByRole('button', { name: 'Delete the workspace' })
  await expect(moveWorkspace).toBeDisabled()
  await leaving
    .getByRole('textbox', { name: 'Type Trash Exercise to confirm' })
    .fill('Trash Exercise')
  const last = leaving.getByRole('checkbox', {
    name: 'I understand and want to move it to the trash.',
  })
  if (await last.isVisible()) await last.check()
  await moveWorkspace.click()
  await expect(page).toHaveURL(/\/settings\/trash$/)
  await page.goto('/settings/server/sources?open=server.deletedWorkspaces')
  const row = page
    .locator('[data-line="server.deletedWorkspaces"]')
    .getByRole('listitem')
    .filter({ hasText: 'Trash Exercise' })
  await expect(row).toBeVisible()
  await row.getByRole('button', { name: 'Restore Trash Exercise' }).click()
  await expect(row).toHaveCount(0)
  await page.goto(projectPath)
  await expect(page.getByRole('heading', { name: 'Release Notes', exact: true })).toBeVisible()
})

test('offline edits survive the read-only snapshot and sync after restore', async ({ page }) => {
  await signInAdmin(page.request)
  const workspace = await createWorkspace(page.request, 'Snapshot Exercise', 'snapshot-exercise')
  const project = await (
    await page.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Handbooks', default_level_rank: 10 },
    })
  ).json()
  const doc = await (
    await page.request.post(`/api/v1/projects/${project.id}/pages`, {
      data: { title: 'Procedures' },
    })
  ).json()
  const seed = await page.request.put(`/api/v1/pages/${doc.id}/content`, {
    data: { base_version: 0, text: 'Procedures for reviewers' },
  })
  expect(seed.ok()).toBe(true)
  await page.clock.install()
  let mode: 'online' | 'offline' | 'snapshot' = 'online'
  const connected: WebSocketRoute[] = []
  await page.routeWebSocket(`**/realtime/pages/${doc.id}*`, (socket) => {
    if (mode === 'online') {
      connected.push(socket)
      socket.connectToServer()
    } else void socket.close({ code: mode === 'snapshot' ? 4409 : 4000 })
  })
  await page.route(`**/pages/${doc.id}/content`, (route) =>
    mode === 'snapshot'
      ? route.fulfill({
          json: { version: 1, text: 'Visible instructions', content: null, snapshot_only: true },
        })
      : route.continue(),
  )
  await page.goto(`/w/${workspace.slug}/p/${project.slug}/pages/${doc.id}`)
  const editor = page.locator('.syna-editor [contenteditable=true]').first()
  await expect(editor).toContainText('Procedures for reviewers')
  await expect(page.getByRole('main').getByText('Saved', { exact: true })).toBeVisible()
  const summary = () => page.request.get(`/api/v1/pages/${doc.id}/summary`)
  const summaryBefore = (await (await summary()).json()).revision
  const status = page.getByRole('button', { name: 'Unverified', exact: true })
  const verification = page.getByRole('dialog', { name: 'Verification' })
  const verify = verification.getByRole('button', { name: 'Verify page' })
  mode = 'offline'
  for (const socket of connected) await socket.close({ code: 4000 })
  await expect(page.getByText('Offline, reconnecting', { exact: true })).toBeVisible()
  await editor.click()
  await page.keyboard.insertText('Keep this offline edit')
  await expect(editor).toContainText('Keep this offline edit')
  mode = 'snapshot'
  await page.clock.fastForward(5_000)
  await expect(page.getByText('Visible instructions', { exact: true })).toBeVisible()
  await expect(editor).toHaveCount(0)
  await expect(page.getByText('Keep this offline edit', { exact: true })).toHaveCount(0)
  await status.click()
  await expect(verification).toBeVisible()
  await expect(verify).toHaveCount(0)
  await page.keyboard.press('Escape')
  await page.clock.fastForward(5_000)
  mode = 'online'
  await page.clock.fastForward(21_000)
  await expect(editor).toContainText('Keep this offline edit')
  await status.click()
  await expect(verify).toBeEnabled()
  await expect
    .poll(async () => {
      const response = await page.request.get(`/api/v1/pages/${doc.id}/content`)
      return (await response.json()).text
    })
    .toContain('Keep this offline edit')
  // Verifying confirms the summary the page shows, which the edit changed once it was taken in.
  await expect.poll(async () => (await (await summary()).json()).revision).not.toBe(summaryBefore)
  await page.reload()
  await expect(editor).toContainText('Keep this offline edit')
  await status.click()
  await expect(verify).toBeEnabled()
  const [verified] = await Promise.all([
    page.waitForResponse(
      (response) =>
        response.url().endsWith(`/pages/${doc.id}/verification`) &&
        response.request().method() === 'POST',
    ),
    verify.click(),
  ])
  expect(verified.ok()).toBe(true)
})
