import { execFileSync } from 'node:child_process'
import { expect, test } from '@playwright/test'
import type { APIRequestContext, BrowserContext, Page } from '@playwright/test'

// Must match e2e/stack.py.
const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
const WORKSPACE = 'archive-lab'
const DATABASE = process.env.SYNA_E2E_DATABASE ?? 'syna_e2e'

test.describe.configure({ mode: 'serial' })

let context: BrowserContext
let page: Page
let general: string

async function json<T>(response: Awaited<ReturnType<APIRequestContext['get']>>) {
  expect(response.ok(), await response.text()).toBe(true)
  return (await response.json()) as T
}

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext()
  page = await context.newPage()
  const request = context.request
  await json(
    await request.post('/api/v1/auth/setup', {
      data: { setup_token: SETUP_TOKEN, name: ada.name, email: ada.email, password: ada.password },
    }),
  )
  const workspace = await json<{ id: string }>(
    await request.post('/api/v1/workspaces', { data: { name: 'Archive Lab', slug: WORKSPACE } }),
  )
  const projects = await json<{ id: string; is_default: boolean }[]>(
    await request.get(`/api/v1/workspaces/${workspace.id}/projects`),
  )
  general = projects.find((project) => project.is_default)!.id
  const me = await json<{ user: { id: string } }>(await request.get('/api/v1/auth/me'))
  execFileSync(
    'uv',
    [
      ...['run', '--directory', '../backend', 'python', '../frontend/e2e/seed_waiting_items.py'],
      ...[general, me.user.id, '120'],
    ],
    { env: { ...process.env, SYNA_E2E_DATABASE: DATABASE } },
  )
})

test.afterAll(async () => {
  await context?.close()
})

test('a photo of a document is read, or the file says why it was not', async () => {
  const sheet = await context.newPage()
  await sheet.setViewportSize({ width: 1240, height: 700 })
  await sheet.setContent(
    '<body style="margin:80px;font:44px/2 Arial;background:#fff;color:#000">' +
      '<p>Rental contract</p><p>The rent is 850 euro a month</p><p>It ends on 31 May 2026</p>',
  )
  const photo = await sheet.screenshot()
  await sheet.close()

  await page.goto(`/w/${WORKSPACE}/memories`)
  await page.getByRole('button', { name: 'Upload files' }).first().click()
  const dialog = page.getByRole('dialog', { name: 'Upload files' })
  await expect(dialog).toContainText('scans and photos of documents')
  await dialog
    .locator('input[type=file]')
    .setInputFiles({ name: 'contract.png', mimeType: 'image/png', buffer: photo })
  await dialog.getByRole('button', { name: 'Upload 1 file' }).click()

  const dock = page.getByRole('region', { name: 'Uploads and imports' })
  // The server of the suite may or may not have Tesseract.
  await expect(dock).toContainText(/Read from a scan|does not read scans yet/, { timeout: 25_000 })
  const read = await dock.getByText('Read from a scan').isVisible()
  await page.goto(`/w/${WORKSPACE}/memories`)
  await page.getByRole('link', { name: /contract\.png/ }).click()
  const panel = page.getByRole('complementary', { name: 'Memory' })
  if (read) {
    await expect(panel).toContainText('check amounts and dates on the original')
    await expect(panel).toContainText('The rent is 850 euro')
    await page.goto(`/w/${WORKSPACE}/search?q=rent+850+euro`)
    await expect(page.getByRole('main')).toContainText('Read from a scan')
  } else {
    await expect(panel).toContainText('does not read scans yet')
    await expect(panel.getByRole('button', { name: 'Read the text again' })).toBeVisible()
  }
})

test('the items of a large import wait, and one decides with the numbers in sight', async () => {
  await page.goto(`/w/${WORKSPACE}/automations`)
  const row = page
    .getByRole('listitem')
    .filter({ has: page.getByRole('link', { name: 'Summarise long items', exact: true }) })
  await expect(row).toContainText('120 items wait for you to decide')
  await row.getByRole('link', { name: 'Summarise long items' }).click()

  const note = page.getByRole('note').filter({ hasText: 'waiting' })
  await expect(note).toContainText('120 items are waiting')
  await note.getByRole('button', { name: 'Run on these too' }).click()
  const dialog = page.getByRole('dialog', { name: 'Run the rule on these too?' })
  await expect(dialog).toContainText('about 100 model calls')
  await dialog.getByRole('radio', { name: 'All (120)' }).click()
  await expect(dialog).toContainText('about 120 model calls')
  await dialog.getByRole('radio', { name: 'The latest 100' }).click()
  await dialog.getByRole('button', { name: 'Run on 100 items' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(note).toContainText('working on 100 items')
  await expect(note).toContainText('20 items are waiting')

  await note.getByRole('button', { name: 'Stop' }).click()
  await expect(note).toContainText('120 items are waiting')
  await note.getByRole('button', { name: 'Leave them' }).click()
  await page
    .getByRole('dialog', { name: 'Leave these items alone?' })
    .getByRole('button', { name: 'Leave them' })
    .click()
  await expect(note).toHaveCount(0)

  await page.goto(`/w/${WORKSPACE}/automations?lang=it`)
  await expect(page.getByRole('main')).toContainText('120 elementi aspettano una tua decisione')
  await page.goto(`/w/${WORKSPACE}/automations?lang=en`)
})
