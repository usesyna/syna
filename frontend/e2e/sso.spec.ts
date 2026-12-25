import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { OIDC_URL, openLine, settingLine, signInAdmin } from './support'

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

/** The technical details of the providers, among the advanced lines of the accounts. */
async function openDetails() {
  await adminPage.goto('/settings/server/users?open=server.ssoDetails')
  return openLine(adminPage, 'server.ssoDetails')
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
  // The page that had the providers moved: its address leads to the new one.
  await adminPage.goto('/settings/server/sign-in')
  await expect(adminPage).toHaveURL(/\/settings\/server\/users/)
  const sso = settingLine(adminPage, 'server.sso')
  await expect(sso).toContainText('No, only with email and password')

  // Turning it on with nothing set up asks for the provider.
  await sso.getByRole('switch').click()
  const dialog = adminPage.getByRole('dialog', { name: 'Add a company sign-in' })
  await dialog.getByText('How to connect it, in five steps').click()
  await expect(dialog.getByRole('textbox', { name: 'Address to come back to' })).toHaveValue(
    /\/api\/v1\/auth\/oidc\/callback$/,
  )

  // Mistakes are named before anything is sent.
  await dialog.getByRole('textbox', { name: 'Address (issuer)' }).fill('http://login.acme.com')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog.getByText('Use an https address')).toBeVisible()
  await expect(dialog.getByText('Give the provider a name.')).toBeVisible()

  await dialog.getByRole('textbox', { name: 'Name on the button' }).fill('Fake IdP')
  await dialog.getByRole('textbox', { name: 'Address (issuer)' }).fill(OIDC_URL)
  await dialog.getByRole('textbox', { name: 'Client ID' }).fill('syna-e2e')
  await dialog.getByLabel('Client secret').fill('e2e-secret')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog).toBeHidden()
  await expect(sso).toContainText('Yes, with Fake IdP')
  await expect(sso.getByRole('switch')).toBeChecked()

  // At first only people with an invite get in: the domains are chosen apart.
  const who = await openLine(adminPage, 'server.ssoWho')
  await expect(who).toContainText('Only who has an invite')
  await who.getByRole('radio', { name: /^Anyone with a company email/ }).click()
  await who.getByRole('textbox', { name: 'Email domains' }).fill('not a domain')
  await who.getByRole('button', { name: 'Save' }).click()
  await expect(who.getByText("doesn't look like a domain name")).toBeVisible()
  await who.getByRole('textbox', { name: 'Email domains' }).fill('example.com')
  await who.getByRole('button', { name: 'Save' }).click()
  await expect(who).toContainText('Anyone with an email @example.com')

  const details = await openDetails()
  await expect(details).toContainText('Saved, hidden')
  // The secret is never shown again.
  await expect(adminPage.getByText('e2e-secret')).toHaveCount(0)

  // "Test sign-in" opens the start address in a new tab.
  const test = details.getByRole('link', { name: /Test the sign-in with Fake IdP/ })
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
  await expect(settingLine(page, 'you.password')).toContainText(
    'None, you sign in with your company account',
  )
  const twoStep = await openLine(page, 'you.twoStep')
  await expect(twoStep).toContainText('have no password')
  await expect(twoStep.getByRole('button', { name: 'Turn on the code' })).toHaveCount(0)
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
  const details = await openDetails()
  await details.getByRole('button', { name: 'Edit' }).click()
  const dialog = adminPage.getByRole('dialog', { name: 'Fake IdP' })
  await expect(dialog.getByText('Set', { exact: true })).toBeVisible()
  await expect(dialog.getByLabel('Client secret')).toHaveCount(0)
  await dialog.getByRole('textbox', { name: 'Name on the button' }).fill('Acme Identity')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(details).toContainText('Acme Identity, set up')

  // Disabled: the sign-in page no longer offers it, and the settings stay.
  const sso = settingLine(adminPage, 'server.sso')
  await sso.getByRole('switch').click()
  const off = adminPage.getByRole('dialog', { name: 'Remove sign-in with Acme Identity?' })
  await expect(off).toContainText('People already signed in stay signed in')
  await off.getByRole('button', { name: 'Remove' }).click()
  await expect(sso).toContainText('No, only with email and password')
  await expect(details).toContainText('Acme Identity, set up')
  const anonymous = await browser.newContext()
  const login = await anonymous.newPage()
  await login.goto('/login')
  await expect(login.getByRole('heading', { name: 'Sign in to Syna' })).toBeVisible()
  await expect(login.getByRole('link', { name: /Continue with/ })).toHaveCount(0)
  await anonymous.close()

  await details.getByRole('button', { name: 'Edit' }).click()
  await adminPage
    .getByRole('dialog', { name: 'Acme Identity' })
    .getByRole('button', { name: 'Remove this sign-in' })
    .click()
  const confirm = adminPage.getByRole('dialog', { name: 'Remove Acme Identity?' })
  await expect(confirm).toContainText('Accounts and people already signed in stay as they are')
  await confirm.getByRole('button', { name: 'Remove' }).click()
  await expect(details).toContainText('Nothing set up yet')
})
