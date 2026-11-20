import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin } from './support'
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
  await expect(page.getByRole('main').getByText(eva.email)).toBeVisible()
  await page.getByRole('textbox', { name: 'Name' }).fill('Eva Brown')
  // The meeting link below has its own Save.
  await page.getByRole('region', { name: 'Profile' }).getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Name saved', { exact: true })).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Name' })).toHaveValue('Eva Brown')
  const me = await (await context.request.get('/api/v1/auth/me')).json()
  expect(me.user.name).toBe('Eva Brown')
})

test('the language is applied at once, kept in the account, and follows to other browsers', async ({
  browser,
}) => {
  // Language and theme are in Appearance and language, apart from the profile.
  await page.goto('/settings/you/appearance')
  await page.getByRole('radio', { name: 'Italiano' }).click()
  await expect(page.getByRole('link', { name: 'Sicurezza' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Lingua', exact: true })).toBeVisible()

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

  await page.getByRole('radio', { name: 'English' }).click()
  await expect(page.getByRole('link', { name: 'Security' })).toBeVisible()
})

test('the theme is chosen in Appearance and language', async () => {
  await page.getByRole('radio', { name: 'Dark' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await page.getByRole('radio', { name: 'Light' }).click()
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

test('the password is changed, and the other sessions end', async ({ browser }) => {
  const second = await signedIn(browser, eva)
  await page.goto('/settings/you/security')
  await expect(page.getByRole('listitem').filter({ hasText: 'Signed in' })).toHaveCount(2)

  await page.getByLabel('Current password').fill('not-my-password')
  await page.getByLabel('New password', { exact: true }).fill('evergreen-two-2')
  await page.getByLabel('Repeat the new password').fill('evergreen-two-2')
  await page.getByRole('button', { name: 'Change password' }).click()
  await expect(page.getByRole('alert')).toContainText("current password isn't right")

  await page.getByLabel('Current password').fill(eva.password)
  await page.getByRole('button', { name: 'Change password' }).click()
  await expect(page.getByText('Password changed', { exact: true })).toBeVisible()
  eva.password = 'evergreen-two-2'

  expect((await second.request.get('/api/v1/auth/me')).status()).toBe(401)
  await second.close()
})

test('sessions are listed, and each one can be ended', async ({ browser }) => {
  const second = await signedIn(browser, eva)
  const third = await signedIn(browser, eva)
  await page.goto('/settings/you/security')
  const rows = page.getByRole('listitem').filter({ hasText: 'Signed in' })
  await expect(rows).toHaveCount(3)
  await expect(rows.filter({ hasText: 'This browser' })).toHaveCount(1)

  // One by one...
  await rows.filter({ hasNotText: 'This browser' }).first().getByRole('button').click()
  await expect(page.getByText('Session ended', { exact: true })).toBeVisible()
  await expect(rows).toHaveCount(2)

  // ...or all the others at once.
  await page.getByRole('button', { name: 'Sign out everywhere else' }).click()
  await expect(rows).toHaveCount(1)
  await expect(page.getByText('This is the only browser signed in.')).toBeVisible()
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
  await adminPage.getByRole('button', { name: 'Create a new link for guest@example.com' }).click()
  const dialog = adminPage.getByRole('dialog')
  await expect(dialog).toContainText('stops working at once')
  await dialog.getByRole('button', { name: 'Create new link' }).click()
  const link = await dialog.getByRole('textbox', { name: 'Invitation link' }).inputValue()
  const newToken = link.split('/invite/')[1]!
  expect(newToken).not.toBe(oldToken)
  await dialog.getByRole('button', { name: 'Done' }).click()

  const anonymous = await browser.newContext()
  expect((await anonymous.request.get(`/api/v1/auth/invites/${oldToken}`)).status()).toBe(404)
  expect((await anonymous.request.get(`/api/v1/auth/invites/${newToken}`)).status()).toBe(200)
  await anonymous.close()
  await adminPage.close()
})
