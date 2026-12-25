import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, createWorkspace, openLine, settingLine, signedIn, signInAdmin } from './support'
import type { Person } from './support'

// The account of one person, told in order: profile, language, appearance, password, sessions.
test.describe.configure({ mode: 'serial' })

const eva: Person = { name: 'Eva Green', email: 'eva@example.com', password: 'evergreen-one-1' }

let admin: BrowserContext
let workspaceId: string
let slug: string
let context: BrowserContext
let page: Page

test.beforeAll(async ({ browser }) => {
  admin = await browser.newContext()
  await signInAdmin(admin.request)
  const workspace = await createWorkspace(admin.request, 'Account Lab', 'account-lab')
  workspaceId = workspace.id
  slug = workspace.slug
  await addMember(admin.request, browser, workspaceId, eva)
  context = await signedIn(browser, eva)
  page = await context.newPage()
})

test.afterAll(async () => {
  await context?.close()
  await admin?.close()
})

test('the name is changed from the profile', async () => {
  await page.goto('/settings/you/profile')
  await expect(settingLine(page, 'you.address')).toContainText(eva.email)
  const line = await openLine(page, 'you.name')
  await line.getByRole('textbox', { name: 'Name' }).fill('Eva Brown')
  await line.getByRole('button', { name: 'Save' }).click()
  await expect(line.getByRole('status').first()).toContainText('Saved')
  await expect(line).toContainText('Eva Brown')
  const me = await (await context.request.get('/api/v1/auth/me')).json()
  expect(me.user.name).toBe('Eva Brown')
})

test('the language is applied at once, kept in the account, and follows to other browsers', async ({
  browser,
}) => {
  // Language and theme had a page of their own: its address leads to the profile.
  await page.goto('/settings/you/appearance')
  await expect(page).toHaveURL(/\/settings\/you\/profile/)
  const line = await openLine(page, 'you.language')
  await line.getByRole('radio', { name: 'Italiano' }).click()
  await expect(page.getByRole('link', { name: 'Sicurezza' })).toBeVisible()
  await expect(line).toContainText('Lingua')

  // Saved in the account: a browser that has never seen the app opens it in Italian.
  await expect
    .poll(async () => (await (await context.request.get('/api/v1/auth/me')).json()).user.language)
    .toBe('it')
  const elsewhere = await signedIn(browser, eva)
  const other = await elsewhere.newPage()
  await other.goto('/settings/you/profile')
  await expect(other.getByRole('link', { name: 'Sicurezza' })).toBeVisible()
  await elsewhere.request.post('/api/v1/auth/logout')
  await elsewhere.close()

  await openLine(page, 'you.language')
  await line.getByRole('radio', { name: 'English' }).click()
  await expect(page.getByRole('link', { name: 'Security' })).toBeVisible()
})

test('the theme is chosen in the profile', async () => {
  const line = await openLine(page, 'you.theme')
  await line.getByRole('radio', { name: 'Dark' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await openLine(page, 'you.theme')
  await line.getByRole('radio', { name: 'Light' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
})

test('the account is reachable from the command palette', async () => {
  await page.goto(`/w/${slug}`)
  await expect(page.getByRole('button', { name: /Search or jump to/ })).toBeVisible()
  await page.keyboard.press('Control+k')
  const palette = page.getByRole('dialog', { name: 'Search or jump to' })
  await palette.getByRole('combobox').fill('Security')
  await palette.getByRole('option', { name: 'Security and two-step verification' }).click()
  await expect(page).toHaveURL(/\/settings\/you\/security$/)
})

/** The browsers signed in, one line each. */
const sessions = () => page.locator('[data-line^="session:"]')

test('the password is changed, and the other sessions end', async ({ browser }) => {
  const second = await signedIn(browser, eva)
  await page.goto('/settings/you/security')
  await expect(sessions()).toHaveCount(2)

  const line = await openLine(page, 'you.password')
  await line.getByLabel('Current one').fill('not-my-password')
  await line.getByLabel('New one').fill('evergreen-two-2')
  await line.getByRole('button', { name: 'Change password' }).click()
  await expect(line.getByRole('alert')).toContainText("current password isn't right")

  await line.getByLabel('Current one').fill(eva.password)
  await line.getByRole('button', { name: 'Change password' }).click()
  await expect(
    page.getByText('Password changed. The other browsers are signed out.', { exact: true }),
  ).toBeVisible()
  eva.password = 'evergreen-two-2'

  expect((await second.request.get('/api/v1/auth/me')).status()).toBe(401)
  await second.close()
})

test('sessions are listed, and each one can be ended', async ({ browser }) => {
  const second = await signedIn(browser, eva)
  const third = await signedIn(browser, eva)
  await page.goto('/settings/you/security')
  const rows = sessions()
  await expect(rows).toHaveCount(3)
  await expect(rows.filter({ hasText: 'You are here' })).toHaveCount(1)

  // One by one...
  await rows
    .filter({ hasNotText: 'You are here' })
    .first()
    .getByRole('button', { name: /^Sign out of the browser/ })
    .click()
  await expect(page.getByText('Done, you are out of that browser.', { exact: true })).toBeVisible()
  await expect(rows).toHaveCount(2)

  // ...or all the others at once.
  await page.getByRole('button', { name: 'Sign out of all the others' }).click()
  await expect(rows).toHaveCount(1)
  await expect(page.getByRole('button', { name: 'Sign out of all the others' })).toHaveCount(0)
  expect((await second.request.get('/api/v1/auth/me')).status()).toBe(401)
  expect((await third.request.get('/api/v1/auth/me')).status()).toBe(401)
  await second.close()
  await third.close()
})

test('a pending invitation gets a new link, and the old one stops working', async ({ browser }) => {
  const invite = await admin.request.post(`/api/v1/workspaces/${workspaceId}/invites`, {
    data: { email: 'guest@example.com', role: 'viewer', clearance_rank: 10, projects: [] },
  })
  expect(invite.ok()).toBe(true)
  const { token: oldToken } = (await invite.json()) as { token: string }

  const adminPage = await admin.newPage()
  await adminPage.goto(`/settings/w/${slug}/people`)
  const waiting = adminPage
    .locator('[data-line^="invite:"]')
    .filter({ hasText: 'guest@example.com' })
  const line = await openLine(adminPage, (await waiting.getAttribute('data-line'))!)
  await line.getByRole('button', { name: 'Make a new link' }).click()
  const dialog = adminPage.getByRole('dialog')
  await expect(dialog).toContainText('stops working at once')
  // The link is copied, or stays on screen where the clipboard is closed: read it as it arrives.
  const made = adminPage.waitForResponse((response) => response.url().endsWith('/regenerate'))
  await dialog.getByRole('button', { name: 'Create new link' }).click()
  const { link } = (await (await made).json()) as { link: string }
  const newToken = link.split('/invite/')[1]!
  expect(newToken).not.toBe(oldToken)

  const anonymous = await browser.newContext()
  expect((await anonymous.request.get(`/api/v1/auth/invites/${oldToken}`)).status()).toBe(404)
  expect((await anonymous.request.get(`/api/v1/auth/invites/${newToken}`)).status()).toBe(200)
  await anonymous.close()
  await adminPage.close()
})
