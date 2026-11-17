import { readFile } from 'node:fs/promises'
import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import {
  addMember,
  backend,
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
import { totp } from './totp'

// Two-step verification of one person, told in order: enrol, sign out, sign in with a code and with
// a recovery code, sensitive changes asking for a code again, and turning it off.
test.describe.configure({ mode: 'serial' })

const mia: Person = { name: 'Mia Rossi', email: 'mia@example.com', password: 'first-password-1' }
const noor: Person = { name: 'Noor Okafor', email: 'noor@example.com', password: 'noor-password-1' }
const RECOVERY = /[a-z2-7]{4}(?:-[a-z2-7]{4}){3}/

let context: BrowserContext
let page: Page
let secret = ''
let recoveryCodes: string[] = []

test.beforeAll(async ({ browser }) => {
  const adminContext = await browser.newContext()
  await signInAdmin(adminContext.request)
  const workspace = await createWorkspace(adminContext.request, 'Security Lab', 'security-lab')
  await addMember(adminContext.request, browser, workspace.id, mia)
  await addMember(adminContext.request, browser, workspace.id, noor)
  await adminContext.close()
  context = await signedIn(browser, mia)
  page = await context.newPage()
})

test.afterAll(async () => {
  await context.close()
})

test('enrol: password, QR code, first code, recovery codes that cannot be skipped', async () => {
  await page.goto('/account/security')
  await page.getByRole('button', { name: 'Turn on' }).click()

  const dialog = page.getByRole('dialog', { name: 'Turn on two-step verification' })
  // A wrong password is refused, and the dialog explains what to do.
  await dialog.getByLabel('Your password').fill('not-my-password')
  await dialog.getByRole('button', { name: 'Continue' }).click()
  await expect(dialog.getByRole('alert')).toContainText("password isn't right")
  await dialog.getByLabel('Your password').fill(mia.password)
  await dialog.getByRole('button', { name: 'Continue' }).click()

  // The QR code is drawn here, and the key can be typed by hand.
  await expect(page.getByRole('dialog', { name: 'Scan the code with your app' })).toBeVisible()
  await expect(page.getByRole('img', { name: /QR code/ })).toBeVisible()
  secret = ((await page.getByLabel('Setup key').textContent()) ?? '').replace(/\s/g, '')
  expect(secret).toMatch(/^[A-Z2-7]{32}$/)
  await page.getByRole('button', { name: 'Continue' }).click()

  await expect(page.getByRole('heading', { name: 'Enter the first code' })).toBeVisible()
  await codeField(page).fill('000000')
  await expect(page.getByText("That code isn't right")).toBeVisible()
  // Typed one digit at a time: the sixth turns it on.
  await codeField(page).pressSequentially(totp(secret))

  const codes = page.getByRole('dialog', { name: 'Save your recovery codes' })
  await expect(codes).toBeVisible()
  recoveryCodes = (await codes.getByRole('listitem').allTextContents()).map(
    (text) => RECOVERY.exec(text)![0],
  )
  expect(recoveryCodes).toHaveLength(10)

  // There is no way out until the person says the codes are saved.
  await page.keyboard.press('Escape')
  await expect(codes).toBeVisible()
  await page.mouse.click(5, 5)
  await expect(codes).toBeVisible()
  await expect(codes.getByRole('button', { name: 'Done' })).toBeDisabled()
  await expect(codes.getByRole('button', { name: 'Close' })).toHaveCount(0)

  const download = page.waitForEvent('download')
  await codes.getByRole('button', { name: 'Download as text file' }).click()
  const file = await download
  expect(file.suggestedFilename()).toBe('syna-recovery-codes.txt')
  const text = await readFile((await file.path())!, 'utf8')
  for (const code of recoveryCodes) expect(text).toContain(code)

  await codes.getByRole('checkbox', { name: /I've saved my recovery codes/ }).click()
  await codes.getByRole('button', { name: 'Done' }).click()
  await expect(codes).toHaveCount(0)
  await expect(page.getByText('Two-step verification is on')).toBeVisible()
  await expect(page.getByText('10 recovery codes left')).toBeVisible()
})

test('sign in asks for the code: a wrong one is explained, the right one signs in', async () => {
  await signOut(page)
  await fillSignIn(page, mia)
  await expect(page.getByRole('heading', { name: "Check it's you" })).toBeVisible()
  await expect(page.getByText('finish signing in as mia@example.com')).toBeVisible()

  await codeField(page).fill('000000')
  await expect(page.getByText("That code isn't right")).toBeVisible()
  // The field starts over, ready for the next try.
  await expect(codeField(page)).toHaveValue('')

  // The sixth digit signs in by itself.
  await codeField(page).fill(nextCode(secret))
  await expect(page).not.toHaveURL(/\/login/)
  await expect(page.getByRole('button', { name: /Switch workspace/ })).toBeVisible()
})

test('sign in with a recovery code, which cannot be used twice', async () => {
  await signOut(page)
  await fillSignIn(page, mia)
  await page.getByRole('button', { name: 'Use a recovery code instead' }).click()
  await page.getByRole('textbox', { name: 'Recovery code' }).fill(recoveryCodes[0]!)
  await page.getByRole('button', { name: 'Verify and sign in' }).click()
  await expect(page).not.toHaveURL(/\/login/)

  await page.goto('/account/security')
  await expect(page.getByText('9 recovery codes left')).toBeVisible()

  await signOut(page)
  await fillSignIn(page, mia)
  await page.getByRole('button', { name: 'Use a recovery code instead' }).click()
  await page.getByRole('textbox', { name: 'Recovery code' }).fill(recoveryCodes[0]!)
  await page.getByRole('button', { name: 'Verify and sign in' }).click()
  await expect(page.getByText("That code isn't right")).toBeVisible()
  await expect(page).toHaveURL(/\/login/)

  // Going back starts over with the password.
  await page.getByRole('button', { name: 'Use a different account' }).click()
  await expect(page.getByRole('heading', { name: 'Sign in to Syna' })).toBeVisible()
  await fillSignIn(page, mia)
  await page.getByRole('button', { name: 'Use a recovery code instead' }).click()
  await page.getByRole('textbox', { name: 'Recovery code' }).fill(recoveryCodes[1]!)
  await page.getByRole('button', { name: 'Verify and sign in' }).click()
  await expect(page).not.toHaveURL(/\/login/)
})

test('creating a token asks for a fresh code, then goes on by itself', async () => {
  backend('age_confirmation.py', mia.email)
  await page.goto('/account/tokens')
  await page.getByRole('button', { name: 'Create token' }).first().click()
  const create = page.getByRole('dialog', { name: 'Create an access token' })
  await create.getByRole('textbox', { name: 'Name' }).fill('Laptop script')
  await create.getByRole('button', { name: 'Create token' }).click()

  const confirm = page.getByRole('dialog', { name: "Confirm it's you" })
  await expect(confirm).toBeVisible()
  await confirm.getByRole('button', { name: 'Use a recovery code instead' }).click()
  await confirm.getByRole('textbox', { name: 'Recovery code' }).fill(recoveryCodes[2]!)
  await confirm.getByRole('button', { name: 'Confirm and continue' }).click()

  // The very same request went through: the token is shown once, with a copy button.
  const created = page.getByRole('dialog', { name: 'Your new token' })
  await expect(created).toBeVisible()
  await expect(created.getByRole('textbox', { name: 'Access token' })).toHaveValue(/.+/)
  await created.getByRole('button', { name: "I've copied it" }).click()
  await expect(page.getByRole('cell', { name: 'Laptop script', exact: true })).toBeVisible()

  // Confirmed a moment ago: a second token needs no new code.
  await page.getByRole('button', { name: 'Create token' }).first().click()
  await create.getByRole('textbox', { name: 'Name' }).fill('Second script')
  await create.getByRole('button', { name: 'Create token' }).click()
  await expect(page.getByRole('dialog', { name: 'Your new token' })).toBeVisible()
  await expect(confirm).toHaveCount(0)
  await page.getByRole('button', { name: "I've copied it" }).click()
})

test('changing the password asks for a code too', async () => {
  backend('age_confirmation.py', mia.email)
  await page.goto('/account/security')
  await page.getByLabel('Current password').fill(mia.password)
  await page.getByLabel('New password', { exact: true }).fill('second-password-2')
  await page.getByLabel('Repeat the new password').fill('second-password-2')
  await page.getByRole('button', { name: 'Change password' }).click()

  const confirm = page.getByRole('dialog', { name: "Confirm it's you" })
  await confirm.getByRole('button', { name: 'Use a recovery code instead' }).click()
  await confirm.getByRole('textbox', { name: 'Recovery code' }).fill(recoveryCodes[3]!)
  await confirm.getByRole('button', { name: 'Confirm and continue' }).click()
  await expect(page.getByText('Password changed', { exact: true })).toBeVisible()
  mia.password = 'second-password-2'
})

test('new recovery codes replace the old ones, and are shown once', async () => {
  await page.goto('/account/security')
  await page.getByRole('button', { name: 'Get new recovery codes' }).click()
  const dialog = page.getByRole('dialog', { name: 'Get new recovery codes' })
  await dialog.getByLabel('Current password').fill(mia.password)
  await dialog.getByRole('button', { name: 'Use a recovery code instead' }).click()
  await dialog.getByRole('textbox', { name: 'Recovery code' }).fill(recoveryCodes[4]!)
  await dialog.getByRole('button', { name: 'Get new codes' }).click()
  const fresh = page.getByRole('dialog', { name: 'Your new recovery codes' })
  await expect(fresh).toBeVisible()
  const next = (await fresh.getByRole('listitem').allTextContents()).map(
    (text) => RECOVERY.exec(text)![0],
  )
  expect(next).toHaveLength(10)
  expect(next).not.toContain(recoveryCodes[4])
  recoveryCodes = next
  await fresh.getByRole('checkbox').click()
  await fresh.getByRole('button', { name: 'Done' }).click()
  await expect(page.getByText('10 recovery codes left')).toBeVisible()
})

test('turn it off: password and a code are needed', async () => {
  await page.getByRole('button', { name: 'Turn off' }).click()
  const dialog = page.getByRole('dialog', { name: 'Turn off two-step verification?' })
  await expect(dialog).toContainText('Workspaces that require two-step verification')
  await dialog.getByLabel('Current password').fill(mia.password)
  await dialog.getByRole('button', { name: 'Use a recovery code instead' }).click()
  await dialog.getByRole('textbox', { name: 'Recovery code' }).fill(recoveryCodes[0]!)
  await dialog.getByRole('button', { name: 'Turn off' }).click()
  await expect(page.getByText('Two-step verification is off').first()).toBeVisible()
  await expect(page.getByRole('button', { name: 'Turn on' })).toBeVisible()

  // Signing in is back to the password alone.
  await signOut(page)
  await fillSignIn(page, mia)
  await expect(page).not.toHaveURL(/\/login/)
})

test('an instance admin resets the two-step verification of a locked-out person', async ({
  browser,
}) => {
  const noorContext = await signedIn(browser, noor)
  await enrolThroughApi(noorContext.request, noor.password)
  await noorContext.close()

  const admin = await browser.newContext()
  await signInAdmin(admin.request)
  const adminPage = await admin.newPage()
  await adminPage.goto('/admin')
  const row = adminPage.getByRole('row', { name: /Noor Okafor/ })
  await expect(row).toContainText('Two-step on')

  await row.getByRole('button', { name: 'Actions for Noor Okafor' }).click()
  await adminPage.getByRole('menuitem', { name: 'Reset two-step verification' }).click()
  const dialog = adminPage.getByRole('dialog', { name: /Reset two-step verification for Noor/ })
  await expect(dialog).toContainText('recovery codes stop working')
  await dialog.getByRole('button', { name: 'Reset two-step verification' }).click()
  await expect(
    adminPage.getByText('Two-step verification of Noor Okafor was reset', { exact: true }),
  ).toBeVisible()
  await expect(row).not.toContainText('Two-step on')

  // Noor signs in with the password alone, and can set it up again.
  const login = await admin.request.post('/api/v1/auth/login', {
    data: { email: noor.email, password: noor.password },
  })
  expect(login.status()).toBe(200)
  await admin.close()
})
