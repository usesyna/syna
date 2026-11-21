import { expect, test } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin } from './support'

test('triages personal captures inline and scopes the queue and count together', async ({
  request,
  browser,
}) => {
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Inbox Studio', 'inbox-studio')
  const editor = {
    name: 'Inbox Editor',
    email: 'inbox-editor@example.com',
    password: 'inbox-editor-passphrase',
  }
  await addMember(request, browser, workspace.id, editor)
  const context = await signedIn(browser, editor)
  const page = await context.newPage()
  for (const title of ['First clipping', 'Second clipping']) {
    const result = await context.request.post('/api/v1/capture', {
      data: { title, note: 'File this clipping' },
    })
    expect(result.ok()).toBeTruthy()
  }
  await page.goto('/w/inbox-studio')
  const sidebar = page.getByRole('complementary', { name: 'Workspace' })
  const link = sidebar.getByRole('link', { name: /^Inbox/ })
  await link.click()
  await expect(page).toHaveURL(/\/inbox$/)
  await expect(link).toContainText('2')
  const main = page.getByRole('main')
  const selected = main.locator('button[data-entry][aria-current=true]')
  let releaseCounts!: () => void
  const countsReady = new Promise<void>((resolve) => {
    releaseCounts = resolve
  })
  const countsUrl = '**/api/v1/me/inbox/counts?*'
  await page.route(
    countsUrl,
    async (route) => {
      await countsReady
      await route.continue()
    },
    { times: 1 },
  )
  try {
    await page.goto('/w/inbox-studio/inbox/')
    await expect(selected).toContainText('Second clipping')
  } finally {
    releaseCounts()
  }
  await expect(link).toContainText('2')
  await page.keyboard.press('j')
  await expect(selected).toContainText('First clipping')
  await page.keyboard.press('s')
  await expect(main.getByRole('button', { name: /First clipping/ })).toHaveCount(0)
  await expect(link).toContainText('1')
  await page.keyboard.press('z')
  await expect(link).toContainText('2')
  await main.getByRole('button', { name: /First clipping/ }).click()
  await expect(main.getByRole('button', { name: /^File into project/ })).toBeEnabled()
  await page.keyboard.press('f')
  const dialog = page.getByRole('dialog', { name: 'File this capture' })
  await dialog.getByLabel('Workspace').selectOption(workspace.id)
  await dialog.getByRole('button', { name: 'File', exact: true }).click()
  await expect(dialog).toHaveCount(0)
  await expect(main.getByRole('button', { name: /First clipping/ })).toHaveCount(0)
  await expect(link).toContainText('1')
  await main.getByRole('radio', { name: 'By workspace' }).click()
  await expect(main.getByRole('heading', { name: /Personal/ })).toBeVisible()
  await sidebar.getByRole('button', { name: /Switch workspace/ }).click()
  await page.getByRole('menuitemradio', { name: /Only Inbox Studio/ }).click()
  await expect(main.getByText("You're up to date")).toBeVisible()
  await expect(link).toHaveText('Inbox')
  await expect(page).toHaveURL(/\/w\/inbox-studio\/inbox\/?$/)
  await context.close()
})
