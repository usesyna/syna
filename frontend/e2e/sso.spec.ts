import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { OIDC_URL, signInAdmin } from './support'

// Single sign-on from both sides: the instance admin sets a provider up, people sign in with it,
// and a failure is explained. The provider is e2e/oidc-provider.ts.
test.describe.configure({ mode: 'serial' })

let admin: BrowserContext
let adminPage: Page

/** Tells the fake provider who signs in next. */
async function identity(body: Record<string, unknown>) {
  const response = await fetch(`${OIDC_URL}/_control`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  expect(response.ok).toBe(true)
}

/** Opens the actions menu of a provider and picks one. */
async function providerAction(provider: string, action: 'Edit' | 'Remove') {
  await adminPage.getByRole('button', { name: `Actions for ${provider}` }).click()
  await adminPage.getByRole('menuitem', { name: action }).click()
}

test.beforeAll(async ({ browser }) => {
  admin = await browser.newContext()
  await signInAdmin(admin.request)
  adminPage = await admin.newPage()
})

test.afterAll(async () => {
  await admin?.close()
})

test('a first provider is added with a guide and the address to register', async () => {
  await adminPage.goto('/settings/server/sign-in')
  await expect(adminPage.getByRole('heading', { name: 'No provider yet' })).toBeVisible()
  await expect(adminPage.getByText('How to connect a provider')).toBeVisible()
  await expect(adminPage.getByRole('textbox', { name: 'Redirect address' })).toHaveValue(
    /\/api\/v1\/auth\/oidc\/callback$/,
  )

  await adminPage.getByRole('button', { name: 'Add provider' }).click()
  const dialog = adminPage.getByRole('dialog', { name: 'Add a provider' })
  // Mistakes are named before anything is sent.
  await dialog.getByRole('textbox', { name: 'Issuer address' }).fill('http://login.acme.com')
  await dialog.getByRole('button', { name: 'Add provider' }).click()
  await expect(dialog.getByText('Use an https address')).toBeVisible()
  await expect(dialog.getByText('Give the provider a name.')).toBeVisible()

  await dialog.getByRole('textbox', { name: 'Name' }).fill('Fake IdP')
  await dialog.getByRole('textbox', { name: 'Issuer address' }).fill(OIDC_URL)
  await dialog.getByRole('textbox', { name: 'Client ID' }).fill('syna-e2e')
  await dialog.getByLabel('Client secret').fill('e2e-secret')
  await dialog.getByRole('textbox', { name: 'Email domains' }).fill('not a domain')
  await dialog.getByRole('button', { name: 'Add provider' }).click()
  await expect(dialog.getByText("doesn't look like a domain name")).toBeVisible()
  await dialog.getByRole('textbox', { name: 'Email domains' }).fill('example.com')
  await dialog.getByRole('button', { name: 'Add provider' }).click()

  const row = adminPage.getByRole('row', { name: /Fake IdP/ })
  await expect(row).toContainText('example.com')
  await expect(row).toContainText('Enabled')
  // The secret is never shown again.
  await expect(adminPage.getByText('e2e-secret')).toHaveCount(0)

  // "Test sign-in" opens the start address in a new tab.
  const test = row.getByRole('link', { name: /Test the sign-in with Fake IdP/ })
  await expect(test).toHaveAttribute('target', '_blank')
  await expect(test).toHaveAttribute('href', /\/api\/v1\/auth\/oidc\/[0-9a-f-]+\/start$/)
})

test('people sign in with it, and land where they were going', async ({ browser }) => {
  await identity({ email: 'sam@example.com', name: 'Sam Single', emailVerified: true })
  const context = await browser.newContext()
  const page = await context.newPage()
  await page.goto('/login?next=/settings/you/security')
  await expect(page.getByRole('group', { name: 'Single sign-on' })).toBeVisible()
  await page.getByRole('link', { name: 'Continue with Fake IdP' }).click()

  // A new account of an allowed domain, with the page they asked for.
  await expect(page).toHaveURL(/\/settings\/you\/security$/)
  await expect(page.getByRole('heading', { name: 'Security', level: 1 })).toBeVisible()
  // It has no password yet, and says what to do about two-step verification.
  await expect(page.getByText(/This account has no password, because/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Turn on' })).toBeDisabled()
  await context.close()
})

test('a failure is explained in plain words, and the destination is not lost', async ({
  browser,
}) => {
  const context = await browser.newContext()
  const page = await context.newPage()

  await identity({ email: 'pat@example.com', name: 'Pat Unverified', emailVerified: false })
  await page.goto('/login?next=/settings/you/tokens')
  await page.getByRole('link', { name: 'Continue with Fake IdP' }).click()
  await expect(page).toHaveURL(/\/login\?sso_error=oidc\.email_not_verified/)
  await expect(page.getByRole('alert')).toContainText("isn't verified yet")

  // Cancelled at the provider.
  await identity({ deny: true })
  await page.getByRole('link', { name: 'Continue with Fake IdP' }).click()
  await expect(page.getByRole('alert')).toContainText("didn't complete the sign-in")

  // Trying again from the error page still goes to the page that was wanted.
  await identity({ email: 'pat@example.com', name: 'Pat Verified', emailVerified: true })
  await page.getByRole('link', { name: 'Continue with Fake IdP' }).click()
  await expect(page).toHaveURL(/\/settings\/you\/tokens$/)
  await context.close()
})

test('a provider is edited, kept secret, disabled and removed', async ({ browser }) => {
  await adminPage.goto('/settings/server/sign-in')
  await providerAction('Fake IdP', 'Edit')
  const dialog = adminPage.getByRole('dialog', { name: 'Edit provider' })
  await expect(dialog.getByText('Set', { exact: true })).toBeVisible()
  await expect(dialog.getByLabel('Client secret')).toHaveCount(0)
  await dialog.getByRole('textbox', { name: 'Name' }).fill('Acme Identity')
  await dialog.getByRole('button', { name: 'Save changes' }).click()
  await expect(adminPage.getByRole('row', { name: /Acme Identity/ })).toBeVisible()

  // Disabled: the sign-in page no longer offers it, and the settings stay.
  await providerAction('Acme Identity', 'Edit')
  await adminPage.getByRole('switch', { name: 'Enabled' }).click()
  await adminPage.getByRole('button', { name: 'Save changes' }).click()
  await expect(adminPage.getByRole('row', { name: /Acme Identity/ })).toContainText('Disabled')
  const anonymous = await browser.newContext()
  const login = await anonymous.newPage()
  await login.goto('/login')
  await expect(login.getByRole('heading', { name: 'Sign in to Syna' })).toBeVisible()
  await expect(login.getByRole('link', { name: /Continue with/ })).toHaveCount(0)
  await anonymous.close()

  await providerAction('Acme Identity', 'Remove')
  const confirm = adminPage.getByRole('dialog', { name: 'Remove Acme Identity?' })
  await expect(confirm).toContainText('Accounts and their sessions stay as they are')
  await confirm.getByRole('button', { name: 'Remove provider' }).click()
  await expect(adminPage.getByRole('heading', { name: 'No provider yet' })).toBeVisible()
})
