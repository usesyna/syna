import { expect, test } from '@playwright/test'
import type { APIRequestContext, BrowserContext, Page } from '@playwright/test'
import { zip } from './documents'
import { attemptSuffix, createWorkspace } from './support'

const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }

test.describe.configure({ mode: 'serial' })

let context: BrowserContext
let page: Page
let slug: string

const at = (seconds: number) => `${1_700_000_000 + seconds}.000100`
const said = (user: string, seconds: number, text: string, more: object = {}) => ({
  type: 'message',
  user,
  ts: at(seconds),
  text,
  ...more,
})

const archive = {
  name: 'slack-export.zip',
  mimeType: 'application/zip',
  buffer: zip({
    'users.json': JSON.stringify([
      { id: 'U1', name: 'ada', profile: { real_name: 'Ada L', email: ada.email } },
      { id: 'U2', name: 'charles', profile: { real_name: 'Charles B', email: 'c@example.org' } },
      { id: 'U3', name: 'mary', profile: { real_name: 'Mary S', email: 'm@example.org' } },
    ]),
    'channels.json': JSON.stringify([
      { id: 'C1', name: 'engines', members: ['U1', 'U2'] },
      { id: 'C2', name: 'lunch', members: ['U2'] },
    ]),
    'dms.json': JSON.stringify([
      { id: 'D1', members: ['U1', 'U2'] },
      { id: 'D2', members: ['U2', 'U3'] },
    ]),
    'engines/2023-11-14.json': JSON.stringify([
      said('U2', 10, 'The *mill* is ready <@U1>', {
        reactions: [{ name: 'tada', users: ['U1', 'U2'], count: 2 }],
      }),
      said('U1', 20, 'I will write the notes'),
    ]),
    'lunch/2023-11-14.json': JSON.stringify([said('U2', 30, 'Pasta at one')]),
    'D1/2023-11-14.json': JSON.stringify([said('U2', 40, 'A word in private')]),
    'D2/2023-11-14.json': JSON.stringify([said('U3', 50, 'A word about Ada')]),
  }),
}

async function signIn(request: APIRequestContext) {
  const setup = await request.post('/api/v1/auth/setup', {
    data: { setup_token: SETUP_TOKEN, name: ada.name, email: ada.email, password: ada.password },
  })
  expect(setup.ok()).toBe(true)
}

test.beforeAll(async ({ browser }, testInfo) => {
  slug = `slack-lab${attemptSuffix(testInfo)}`
  context = await browser.newContext()
  page = await context.newPage()
  await signIn(context.request)
  await createWorkspace(context.request, 'Slack Lab', slug)
})

test.afterAll(async () => {
  await context?.close()
})

test('an admin chooses what comes in from an archive of Slack', async () => {
  await page.goto(`/settings/w/${slug}/calls`)
  await page.getByRole('link', { name: 'Import', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Import from Slack', level: 1 })).toBeVisible()
  await page.locator('input[type=file]').setInputFiles(archive)

  await expect(page.getByRole('heading', { name: 'Choose what comes in', level: 1 })).toBeVisible()
  await expect(page.getByRole('checkbox', { name: /engines/ })).toBeChecked()
  // What is private waits for a choice.
  await expect(page.getByRole('checkbox', { name: /Ada L, Charles B/ })).not.toBeChecked()
  await expect(page.getByLabel('Who Ada L is here')).toHaveValue(/.+/)
  await expect(page.getByLabel('Who Charles B is here')).toHaveValue('')
  await expect(page.getByText('Gets in: Ada L', { exact: true })).toBeVisible()
  await expect(page.getByText('Stays out: Charles B', { exact: true })).toBeVisible()
  // Matching by hand opens nothing: the conversation of two others stays out.
  await page.getByLabel('Who Mary S is here').selectOption({ label: ada.name })
  await expect(page.getByLabel('Who Mary S is here')).toHaveValue(/.+/)
  await expect(page.getByText(/^1 private conversation nobody can enter/)).toBeVisible()
  await expect(page.getByRole('checkbox', { name: /Direct conversation/ })).toHaveCount(0)

  await page.getByRole('checkbox', { name: /lunch/ }).click()
  await page.getByRole('checkbox', { name: /Ada L, Charles B/ }).click()
  await page.getByRole('button', { name: 'Import 3 messages' }).click()
  await expect(page.getByRole('heading', { name: 'The messages are here' })).toBeVisible()
  await expect(page.getByText('3 messages came in.')).toBeVisible()
})

test('the messages read as they were in Slack, and say where they come from', async () => {
  await page.getByRole('link', { name: 'engines' }).click()
  await expect(page.getByText('The mill is ready')).toBeVisible()
  await expect(page.getByText('Charles B', { exact: true })).toBeVisible()
  await expect(page.getByText('from Slack', { exact: true }).first()).toBeVisible()
  await page.getByRole('button', { name: /🎉.*2/ }).hover()
  await expect(page.getByRole('tooltip')).toContainText('You, Charles B')
})

test('the whole import can be taken out again', async () => {
  await page.goto(`/w/${slug}/slack-import`)
  await page.getByRole('button', { name: 'Remove the import' }).click()
  await page.getByRole('button', { name: 'Remove for good' }).click()
  await expect(page.getByText('Removed', { exact: true })).toBeVisible()
  await page.goto('/messages')
  await expect(page.getByText('engines')).toHaveCount(0)
})
