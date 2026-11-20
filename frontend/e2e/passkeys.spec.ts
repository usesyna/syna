import { expect, test } from '@playwright/test'
import type { BrowserContext, CDPSession, Page } from '@playwright/test'
import {
  addMember,
  codeField,
  createWorkspace,
  enrolThroughApi,
  fillSignIn,
  nextCode,
  signedIn,
  signInAdmin,
  signOut,
} from './support'
import type { Person } from './support'

// The passkeys of one person, told in order: add one, rename it, sign in with it, see how the
// session was opened, a prompt that is dismissed, remove it, and the removed one refused.
// The device is Chromium's virtual authenticator: it holds the passkey and verifies the person.
test.describe.configure({ mode: 'serial' })

const petra: Person = {
  name: 'Petra Keller',
  email: 'petra@example.com',
  password: 'petra-password-1',
}

let context: BrowserContext
let page: Page
let device: CDPSession
let authenticatorId = ''

const passkeyRows = () => page.getByRole('listitem').filter({ hasText: /Added / })

test.beforeAll(async ({ browser }) => {
  const adminContext = await browser.newContext()
  await signInAdmin(adminContext.request)
  const workspace = await createWorkspace(adminContext.request, 'Passkey Lab', 'passkey-lab')
  await addMember(adminContext.request, browser, workspace.id, petra)
  await adminContext.close()
  context = await signedIn(browser, petra)
  page = await context.newPage()
  device = await context.newCDPSession(page)
  await device.send('WebAuthn.enable')
  const added = await device.send('WebAuthn.addVirtualAuthenticator', {
    options: {
      protocol: 'ctap2',
      transport: 'internal',
      hasResidentKey: true,
      hasUserVerification: true,
      isUserVerified: true,
      automaticPresenceSimulation: true,
    },
  })
  authenticatorId = added.authenticatorId
})

test.afterAll(async () => {
  await context?.close()
})

test('the address of the app is the site the passkeys belong to', async ({ baseURL }) => {
  const begun = await page.request.post('/api/v1/auth/login/passkey/begin')
  expect(begun.ok()).toBe(true)
  const { options } = (await begun.json()) as { options: { rpId: string } }
  await page.goto('/settings/you/security')
  // The browser refuses a relying party that is not the host of the page it is on.
  expect(options.rpId).toBe(new URL(baseURL!).hostname)
  expect(await page.evaluate(() => window.location.origin)).toBe(new URL(baseURL!).origin)
})

test('add a passkey: confirm, the prompt of the browser, a name', async () => {
  await page.goto('/settings/you/security')
  const section = page.getByRole('region', { name: 'Passkeys' })
  await expect(section).toContainText('A passkey signs you in without your password.')
  await expect(section).toContainText(
    'Password sign-ins are protected by two-step verification, which you turn on separately.',
  )
  await expect(section.getByText('No passkeys yet.')).toBeVisible()

  await section.getByRole('button', { name: 'Add a passkey' }).click()
  const dialog = page.getByRole('dialog', { name: 'Add a passkey' })
  // A wrong password goes no further: the browser is not asked for anything.
  await dialog.getByLabel('Your password').fill('not-my-password')
  await dialog.getByRole('button', { name: 'Continue' }).click()
  await expect(dialog.getByRole('alert')).toContainText("password isn't right")
  await dialog.getByLabel('Your password').fill(petra.password)
  await dialog.getByRole('button', { name: 'Continue' }).click()

  // The virtual authenticator answers the prompt by itself; the passkey then gets its name.
  const naming = page.getByRole('dialog', { name: 'Name your passkey' })
  await expect(naming).toBeVisible()
  await expect(naming.getByLabel('Name')).not.toHaveValue('')
  await naming.getByLabel('Name').fill('Work laptop')
  await naming.getByRole('button', { name: 'Done' }).click()
  await expect(page.getByText('Passkey added', { exact: true })).toBeVisible()

  await expect(passkeyRows()).toHaveCount(1)
  await expect(passkeyRows()).toContainText('Work laptop')
  await expect(passkeyRows()).toContainText('Not used yet')
  // The device holds a discoverable credential for this site.
  const { credentials } = await device.send('WebAuthn.getCredentials', { authenticatorId })
  expect(credentials).toHaveLength(1)
  expect(credentials[0]!.isResidentCredential).toBe(true)
  expect(credentials[0]!.rpId).toBe('localhost')
})

test('the device already holding a passkey is told so', async () => {
  await page.getByRole('button', { name: 'Add a passkey' }).click()
  const dialog = page.getByRole('dialog', { name: 'Add a passkey' })
  await dialog.getByLabel('Your password').fill(petra.password)
  await dialog.getByRole('button', { name: 'Continue' }).click()

  await expect(dialog.getByRole('alert')).toContainText('already holds a passkey')
  // Asking the same device again would only say the same.
  await expect(dialog.getByRole('button', { name: 'Try again' })).toHaveCount(0)
  // One way out with its own name, next to the dialog's cross.
  await expect(dialog.getByRole('button', { name: 'Close', exact: true })).toHaveCount(1)
  await dialog.getByRole('button', { name: 'Done', exact: true }).click()
  await expect(dialog).toBeHidden()
  await expect(passkeyRows()).toHaveCount(1)
})

test('rename a passkey', async () => {
  await page.getByRole('button', { name: 'Rename Work laptop' }).click()
  const field = page.getByRole('textbox', { name: 'Name' })
  await field.fill('')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Give the passkey a name.')).toBeVisible()
  await field.fill("Petra's MacBook")
  await field.press('Enter')
  await expect(page.getByText('Passkey renamed', { exact: true })).toBeVisible()
  await expect(passkeyRows()).toContainText("Petra's MacBook")
})

test('sign in with the passkey, and see it in the sessions', async () => {
  await signOut(page)
  await page.goto('/login?next=%2Fsettings%2Fyou%2Fsecurity')
  await page.getByRole('button', { name: 'Sign in with a passkey' }).click()

  // Nothing typed: the passkey names the account, and the page asked for is where it lands.
  await expect(page).toHaveURL(/\/settings\/you\/security$/)
  const sessions = page.getByRole('listitem').filter({ hasText: 'Signed in' })
  const current = sessions.filter({ hasText: 'This browser' })
  await expect(current).toHaveCount(1)
  await expect(current).toContainText('Passkey')
  await expect(passkeyRows()).toContainText('Last used')
  const me = await page.request.get('/api/v1/auth/me')
  expect(((await me.json()) as { user: { email: string } }).user.email).toBe(petra.email)
})

test('a prompt that is dismissed says so and signs nobody in', async () => {
  await signOut(page)
  // The device does not verify the person: the browser gives up as when the prompt is closed.
  await device.send('WebAuthn.setUserVerified', { authenticatorId, isUserVerified: false })
  await page.getByRole('button', { name: 'Sign in with a passkey' }).click()
  await expect(page.getByRole('alert')).toContainText('Sign-in was cancelled')
  await expect(page).toHaveURL(/\/login$/)
  expect((await page.request.get('/api/v1/auth/me')).status()).toBe(401)
  await device.send('WebAuthn.setUserVerified', { authenticatorId, isUserVerified: true })
})

test('remove the passkey: it asks for the password, and the passkey no longer signs in', async () => {
  await fillSignIn(page, petra)
  await expect(page).not.toHaveURL(/\/login/)
  await page.goto('/settings/you/security')
  await page.getByRole('button', { name: "Remove Petra's MacBook" }).click()
  const dialog = page.getByRole('dialog', { name: 'Remove this passkey?' })
  await expect(dialog).toContainText('will stop signing you in')
  await dialog.getByLabel('Your password').fill(petra.password)
  await dialog.getByRole('button', { name: 'Remove passkey' }).click()
  await expect(page.getByText('Passkey removed', { exact: true })).toBeVisible()
  await expect(page.getByText('No passkeys yet.')).toBeVisible()

  // The device still holds it; the account no longer knows it.
  await signOut(page)
  await page.getByRole('button', { name: 'Sign in with a passkey' }).click()
  await expect(page.getByRole('alert')).toContainText('That passkey is not known here')
  await expect(page).toHaveURL(/\/login$/)
  expect((await page.request.get('/api/v1/auth/me')).status()).toBe(401)
})

test('with two-step verification on, adding a passkey asks for a code too', async () => {
  await fillSignIn(page, petra)
  await expect(page).not.toHaveURL(/\/login/)
  const { secret } = await enrolThroughApi(page.request, petra.password)
  await device.send('WebAuthn.clearCredentials', { authenticatorId })
  await page.goto('/settings/you/security')

  await page.getByRole('button', { name: 'Add a passkey' }).click()
  const dialog = page.getByRole('dialog', { name: 'Add a passkey' })
  await expect(dialog).toContainText('your password and a code')
  await dialog.getByLabel('Current password').fill(petra.password)
  await codeField(dialog).pressSequentially(nextCode(secret))

  const naming = page.getByRole('dialog', { name: 'Name your passkey' })
  await expect(naming).toBeVisible()
  await naming.getByRole('button', { name: 'Done' }).click()
  await expect(passkeyRows()).toHaveCount(1)
  // The passkey did not change what two-step verification means for the account.
  const me = (await (await page.request.get('/api/v1/auth/me')).json()) as {
    user: { two_step_enabled: boolean }
  }
  expect(me.user.two_step_enabled).toBe(true)
})
