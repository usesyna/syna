import { expect, test } from '@playwright/test'
import type { Browser, BrowserContext, Page } from '@playwright/test'

// Must match e2e/stack.py.
const SETUP_TOKEN = 'e2e-setup-token'

const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
const bob = { name: 'Bob Marley', email: 'bob@example.com', password: 'three-little-birds' }

// One story, told in order: each test starts where the previous one ended.
test.describe.configure({ mode: 'serial' })

let context: BrowserContext
let page: Page

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext()
  page = await context.newPage()
})

test.afterAll(async () => {
  await context.close()
})

async function signIn(target: Page, person: { email: string; password: string }) {
  await target.getByRole('textbox', { name: 'Email' }).fill(person.email)
  await target.getByLabel('Password', { exact: true }).fill(person.password)
  await target.getByRole('button', { name: 'Sign in' }).click()
}

async function openUserMenu(target: Page) {
  await target.getByRole('button', { name: 'Preferences' }).click()
}

async function newPage(browser: Browser): Promise<[BrowserContext, Page]> {
  const other = await browser.newContext()
  return [other, await other.newPage()]
}

test('first run: setup creates the admin and lands in a personal workspace', async () => {
  await page.goto('/')
  await expect(page).toHaveURL(/\/setup$/)
  await expect(page.getByRole('heading', { name: 'Set up Syna' })).toBeVisible()

  // A wrong token is refused in plain words.
  await page.getByRole('textbox', { name: 'Setup token' }).fill('not-the-token')
  await page.getByRole('textbox', { name: 'Your name' }).fill(ada.name)
  await page.getByRole('textbox', { name: 'Email' }).fill(ada.email)
  await page.getByLabel('Password', { exact: true }).fill(ada.password)
  await page.getByRole('button', { name: 'Create my account' }).click()
  await expect(page.getByRole('alert')).toContainText("That setup token isn't right")

  await page.getByRole('textbox', { name: 'Setup token' }).fill(SETUP_TOKEN)
  await page.getByRole('button', { name: 'Create my account' }).click()

  await expect(page).toHaveURL(/\/w\/[a-z0-9-]+$/)
  await expect(page.getByRole('heading', { name: 'Welcome, Ada' })).toBeVisible()
  // Nobody to invite in a personal workspace, and no roles on show.
  await expect(page.getByText('Invite your team')).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'People' })).toHaveCount(0)
  await expect(
    page.getByRole('button', { name: /Switch workspace, current: Personal/ }),
  ).toBeVisible()

  // Setup is now closed.
  await page.goto('/setup')
  await expect(page).not.toHaveURL(/\/setup$/)
})

test('sign out, refused sign in, and sign in back to the page asked for', async () => {
  await openUserMenu(page)
  await page.getByRole('menuitem', { name: 'Sign out' }).click()
  await expect(page).toHaveURL(/\/login$/)

  await page.goto('/account/tokens')
  await expect(page).toHaveURL(/\/login\?next=%2Faccount%2Ftokens$/)

  await signIn(page, { email: ada.email, password: 'wrong-password' })
  await expect(page.getByRole('alert')).toContainText("That email and password don't match")

  await signIn(page, ada)
  await expect(page).toHaveURL(/\/account\/tokens$/)
  await expect(page.getByRole('heading', { name: 'Access tokens' })).toBeVisible()
})

test('create a company workspace and a project in it', async () => {
  await page.goto('/')
  await page.getByRole('button', { name: /Switch workspace/ }).click()
  await page.getByRole('menuitem', { name: 'New workspace' }).click()
  const workspaceDialog = page.getByRole('dialog', { name: 'Create a company workspace' })
  await workspaceDialog.getByRole('textbox', { name: 'Workspace name' }).fill('Acme Corp')
  await workspaceDialog.getByRole('button', { name: 'Create workspace' }).click()

  await expect(page).toHaveURL(/\/w\/acme-corp$/)
  await expect(page.getByText('Invite your team')).toBeVisible()
  await expect(page.getByRole('button', { name: /current: Acme Corp/ })).toBeVisible()

  await page.getByRole('button', { name: 'New project' }).click()
  const projectDialog = page.getByRole('dialog', { name: 'New project' })
  await projectDialog.getByRole('textbox', { name: 'Project name' }).fill('Atlas')
  await projectDialog.getByRole('radio', { name: /Only people you add/ }).check()
  await projectDialog
    .getByLabel('Default confidentiality level')
    .selectOption({ label: 'Restricted' })
  await projectDialog.getByRole('radio', { name: /Review them first/ }).check()
  await projectDialog.getByRole('button', { name: 'Create project' }).click()

  await expect(page).toHaveURL(/\/w\/acme-corp\/p\/atlas$/)
  await expect(page.getByRole('heading', { name: 'Atlas', level: 1 })).toBeVisible()
  await expect(page.getByText('Private', { exact: true })).toBeVisible()
  await expect(page.getByText('Restricted', { exact: true })).toBeVisible()
  await expect(page.getByText('Facts reviewed first')).toBeVisible()
  await expect(page.getByRole('link', { name: 'Atlas' })).toHaveAttribute('aria-current', 'page')
})

async function createInvite(email: string): Promise<string> {
  await page.goto('/w/acme-corp/people')
  await page.getByRole('button', { name: 'Invite people' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('textbox', { name: 'Email' }).fill(email)
  await dialog.getByRole('radio', { name: /^Editor/ }).check()
  await dialog.getByRole('button', { name: 'Create invitation' }).click()
  const link = await dialog.getByRole('textbox', { name: 'Invitation link' }).inputValue()
  await dialog.getByRole('button', { name: 'Done' }).click()
  return link
}

test('invite a second person, who joins from another browser', async ({ browser }) => {
  const link = await createInvite(bob.email)
  expect(link).toMatch(/\/invite\//)
  await expect(page.getByRole('cell', { name: bob.email, exact: true })).toBeVisible()

  const [bobContext, bobPage] = await newPage(browser)
  await bobPage.goto(link)
  await expect(bobPage.getByRole('heading', { name: 'Join Acme Corp' })).toBeVisible()
  await expect(bobPage.getByText('Ada Lovelace invited you to join as Editor.')).toBeVisible()
  await bobPage.getByRole('textbox', { name: 'Your name' }).fill(bob.name)
  await bobPage.getByLabel('Choose a password', { exact: true }).fill(bob.password)
  await bobPage.getByRole('button', { name: 'Create account and join' }).click()

  await expect(bobPage).toHaveURL(/\/w\/acme-corp$/)
  await expect(bobPage.getByRole('heading', { name: 'Welcome, Bob' })).toBeVisible()
  // Editors don't invite people: their checklist starts with sources.
  await expect(bobPage.getByText('Invite your team')).toHaveCount(0)

  // An invitation for somebody else is explained, not accepted.
  const carolLink = await createInvite('carol@example.com')
  await bobPage.goto(carolLink)
  await expect(
    bobPage.getByRole('heading', { name: 'This invitation is for someone else' }),
  ).toBeVisible()
  await expect(bobPage.getByText(/sent to carol@example\.com/)).toBeVisible()

  // A used link can't be used again.
  await bobPage.goto(link)
  await expect(
    bobPage.getByRole('heading', { name: "This invitation can't be used" }),
  ).toBeVisible()
  await bobContext.close()

  await page.reload()
  await expect(page.getByRole('cell', { name: /Bob Marley/ })).toBeVisible()
})

test('create an access token, use it, and revoke it', async ({ request }) => {
  await page.goto('/account/tokens')
  await expect(page.getByRole('heading', { name: 'No tokens yet' })).toBeVisible()
  await page.getByRole('button', { name: 'Create token' }).click()

  const dialog = page.getByRole('dialog', { name: 'Create an access token' })
  await dialog.getByRole('textbox', { name: 'Name' }).fill('Laptop script')
  await dialog.getByLabel('Workspaces').selectOption({ label: 'Acme Corp' })
  await dialog.getByRole('checkbox', { name: 'Atlas' }).click()
  await dialog.getByLabel('Highest level it can see').selectOption({ label: 'Internal' })
  await dialog.getByLabel('Expires').selectOption({ label: 'In 30 days' })
  await dialog.getByRole('button', { name: 'Create token' }).click()

  const shown = page.getByRole('dialog', { name: 'Your new token' })
  const token = await shown.getByRole('textbox', { name: 'Access token' }).inputValue()
  expect(token).toMatch(/^syna_pat_/)
  await shown.getByRole('button', { name: "I've copied it" }).click()

  const row = page.getByRole('row', { name: /Laptop script/ })
  await expect(row).toContainText('Read only')
  await expect(row).toContainText('Acme Corp, 1 project, up to Internal')

  const auth = { Authorization: `Bearer ${token}` }
  expect((await request.get('/api/v1/auth/me', { headers: auth })).status()).toBe(200)

  await row.getByRole('button', { name: 'Revoke Laptop script' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Revoke token' }).click()
  await expect(page.getByRole('heading', { name: 'No tokens yet' })).toBeVisible()
  expect((await request.get('/api/v1/auth/me', { headers: auth })).status()).toBe(401)
})

test('an expired session sends to sign in, and back to the same page', async () => {
  await page.goto('/w/acme-corp')
  await expect(page.getByRole('heading', { name: 'Welcome, Ada' })).toBeVisible()
  // Let the home finish loading, so that the first request without a session is the click.
  await page.waitForLoadState('networkidle')
  await context.clearCookies()

  await page.getByRole('link', { name: 'People', exact: true }).click()
  await expect(page).toHaveURL(/\/login\?next=%2Fw%2Facme-corp%2Fpeople$/)
  await signIn(page, ada)
  await expect(page).toHaveURL(/\/w\/acme-corp\/people$/)
  await expect(page.getByRole('heading', { name: 'People', level: 1 })).toBeVisible()
})
