import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin } from './support'
import type { Person } from './support'

// Someone meets an address they cannot open, asks, and who runs the project answers.
test.describe.configure({ mode: 'serial' })

const NOT_HERE = 'It does not exist, or you cannot open it'
const rosa: Person = {
  name: 'Rosa Bruni',
  email: 'rosa@example.com',
  password: 'asking-politely-1',
}

let admin: BrowserContext
let member: BrowserContext
let pageId: string

/** With SYNA_E2E_SHOTS, a picture of what is shown, to look at. */
async function shot(page: Page, name: string) {
  if (process.env.SYNA_E2E_SHOTS)
    await page.screenshot({ path: `${process.env.SYNA_E2E_SHOTS}/${name}.png` })
}

test.beforeAll(async ({ browser }) => {
  admin = await browser.newContext()
  await signInAdmin(admin.request)
  const workspace = await createWorkspace(admin.request, 'Acme', 'acme')
  await addMember(admin.request, browser, workspace.id, rosa, 'viewer')
  const project = await admin.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: { name: 'Prices', visibility: 'private', default_level_rank: 0 },
  })
  expect(project.ok()).toBe(true)
  const page = await admin.request.post(`/api/v1/projects/${(await project.json()).id}/pages`, {
    data: { title: 'Price list 2027', kind: 'doc', level_rank: 0 },
  })
  expect(page.ok()).toBe(true)
  pageId = (await page.json()).id
  member = await signedIn(browser, rosa)
})

test.afterAll(async () => {
  await admin?.close()
  await member?.close()
})

test('the page for what exists and for what does not is the same, before and after asking', async () => {
  const page = await member.newPage()
  const said: string[] = []
  for (const id of [pageId, '00000000-0000-4000-8000-000000000000']) {
    await page.goto(`/w/acme/p/prices/pages/${id}`)
    await expect(page.getByRole('heading', { name: NOT_HERE })).toBeVisible()
    await shot(page, 'a-not-here')
    await page.getByRole('button', { name: 'Ask for access' }).click()
    await page
      .getByRole('textbox', { name: 'A note for who decides' })
      .fill('For the offer to Rossi')
    await shot(page, 'a-asking')
    await page.getByRole('button', { name: 'Send the request' }).click()
    await expect(page.getByRole('status').filter({ hasText: 'Request sent' })).toBeVisible()
    await shot(page, 'a-asked')
    said.push(await page.getByRole('main').innerText())
  }
  expect(said[0]).toBe(said[1])
  await page.close()
})

test('who runs the project answers from the inbox, and the page opens', async () => {
  const page = await admin.newPage()
  await expect(async () => {
    await page.goto('/w/acme/inbox')
    await expect(page.getByText(/asks to open “Price list 2027”/).first()).toBeVisible({
      timeout: 2000,
    })
  }).toPass()
  await page
    .getByText(/asks to open “Price list 2027”/)
    .first()
    .click()
  await expect(page.getByText('For the offer to Rossi')).toBeVisible()
  await expect(page.getByText(/read all of Prices/)).toBeVisible()
  await shot(page, 'a-inbox')
  if (process.env.SYNA_E2E_SHOTS) {
    const { items } = await (await admin.request.get('/api/v1/notifications')).json()
    const path = items.find((item: { kind: string }) => item.kind === 'access_requested').path
    const request = await admin.newPage()
    for (const [width, scheme] of [
      [1920, 'light'],
      [1280, 'dark'],
      [390, 'light'],
      [390, 'dark'],
    ] as const) {
      await request.setViewportSize({ width, height: 900 })
      await request.emulateMedia({ colorScheme: scheme })
      await request.goto(path)
      await expect(request.getByText('For the offer to Rossi')).toBeVisible()
      await shot(request, `a-request-${width}-${scheme}`)
    }
    await request.close()
  }
  await page.getByRole('button', { name: 'Let them in' }).click()
  await expect(page.getByText('Rosa Bruni can open it now').first()).toBeVisible()
  await page.close()

  const reader = await member.newPage()
  await reader.goto(`/w/acme/p/prices/pages/${pageId}`)
  await expect(reader.getByText('Price list 2027').first()).toBeVisible()
  await reader.goto('/w/acme/notifications')
  await expect(reader.getByText('You can now open “Price list 2027”')).toBeVisible()
  await reader.close()
})
