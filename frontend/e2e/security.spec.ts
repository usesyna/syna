import { readFile } from 'node:fs/promises'
import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import {
  ada,
  addMember,
  backend,
  codeField,
  createWorkspace,
  enrolThroughApi,
  fillSignIn,
  nextCode,
  OIDC_URL,
  openAccount,
  openLine,
  settingLine,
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
  await context?.close()
})

test('enrol: password, QR code, first code, recovery codes that cannot be skipped', async () => {
  await page.goto('/settings/you/security')
  const line = await openLine(page, 'you.twoStep')
  await line.getByRole('button', { name: 'Turn on the code' }).click()

  const dialog = page.getByRole('dialog', { name: 'Turn on the code from your phone' })
  // A wrong password is refused, and the dialog explains what to do.
  await dialog.getByLabel('Your password').fill('not-my-password')
  await dialog.getByRole('button', { name: 'Continue' }).click()
  await expect(dialog.getByRole('alert')).toContainText("password isn't right")
  await dialog.getByLabel('Your password').fill(mia.password)
  await dialog.getByRole('button', { name: 'Continue' }).click()

  // The QR code is drawn here, and the key can be typed by hand.
  await expect(page.getByRole('img', { name: 'Code to scan' })).toBeVisible()
  secret = ((await page.getByLabel('Key to type by hand').textContent()) ?? '').replace(/\s/g, '')
  expect(secret).toMatch(/^[A-Z2-7]{32}$/)
  await page.getByRole('button', { name: 'Continue' }).click()

  await expect(page.getByRole('heading', { name: 'The code you read' })).toBeVisible()
  await codeField(page).fill('000000')
  await expect(page.getByText("That code isn't right")).toBeVisible()
  // Typed one digit at a time: the sixth turns it on.
  await codeField(page).pressSequentially(totp(secret))

  const codes = page.getByRole('dialog', { name: 'Your backup codes' })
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

  await codes.getByRole('checkbox', { name: 'I saved them' }).click()
  await codes.getByRole('button', { name: 'Done' }).click()
  await expect(codes).toHaveCount(0)
  await expect(line).toContainText('We ask for it after the password')
  await expect(line).toContainText('10 backup codes left')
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

  await page.goto('/settings/you/security')
  await expect(settingLine(page, 'you.twoStep')).toContainText('9 backup codes left')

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

test('making a key asks for a fresh code, then goes on by itself', async () => {
  if (!recoveryCodes.length) {
    recoveryCodes = (await enrolThroughApi(context.request, mia.password)).recoveryCodes
  }
  backend('age_confirmation.py', mia.email)
  await page.goto('/settings/you/tokens?open=you.newKey')
  const make = settingLine(page, 'you.newKey').getByRole('button', { name: 'Make' })
  await make.click()
  const create = page.getByRole('dialog', { name: 'Make a key' })
  await create.getByRole('textbox', { name: 'Where you will use it' }).fill('Laptop script')
  await create.getByRole('button', { name: 'Make the key' }).click()

  const confirm = page.getByRole('dialog', { name: "Confirm it's you" })
  await expect(confirm).toBeVisible()
  await confirm.getByRole('button', { name: 'Use a recovery code instead' }).click()
  await confirm.getByRole('textbox', { name: 'Recovery code' }).fill(recoveryCodes[2]!)
  await confirm.getByRole('button', { name: 'Confirm and continue' }).click()

  // The very same request went through: the key is shown once, with a copy button.
  const created = page.getByRole('dialog', { name: '“Laptop script” is ready' })
  await expect(created).toBeVisible()
  await expect(created.getByRole('textbox', { name: 'The key' })).toHaveValue(/.+/)
  await expect(created.getByRole('button', { name: 'Copy' })).toBeVisible()
  await created.getByRole('button', { name: 'Done' }).click()
  const row = page.locator('[data-line^="app:"]').filter({ hasText: 'Laptop script' })
  await expect(row).toBeVisible()

  // At a desktop width what it reaches is beside the name, not under it.
  const name = (await row.getByText('Laptop script').boundingBox())!
  const reach = (await row.getByText('Reads in all your workspaces').boundingBox())!
  expect(reach.x).toBeGreaterThan(name.x + name.width)
  expect(Math.abs(reach.y - name.y)).toBeLessThan(name.height)

  // Confirmed a moment ago: a second key needs no new code.
  await make.click()
  await create.getByRole('textbox', { name: 'Where you will use it' }).fill('Second script')
  await create.getByRole('button', { name: 'Make the key' }).click()
  const second = page.getByRole('dialog', { name: '“Second script” is ready' })
  await expect(second).toBeVisible()
  await expect(confirm).toHaveCount(0)
  await second.getByRole('button', { name: 'Done' }).click()
})

test('changing the password asks for a code too', async () => {
  backend('age_confirmation.py', mia.email)
  await page.goto('/settings/you/security')
  const line = await openLine(page, 'you.password')
  await line.getByLabel('Current one').fill(mia.password)
  await line.getByLabel('New one').fill('second-password-2')
  await line.getByRole('button', { name: 'Change password' }).click()

  const confirm = page.getByRole('dialog', { name: "Confirm it's you" })
  await confirm.getByRole('button', { name: 'Use a recovery code instead' }).click()
  await confirm.getByRole('textbox', { name: 'Recovery code' }).fill(recoveryCodes[3]!)
  await confirm.getByRole('button', { name: 'Confirm and continue' }).click()
  await expect(
    page.getByText('Password changed. The other browsers are signed out.', { exact: true }),
  ).toBeVisible()
  mia.password = 'second-password-2'
})

test('new recovery codes replace the old ones, and are shown once', async () => {
  await page.goto('/settings/you/security')
  const line = await openLine(page, 'you.twoStep')
  await line.getByRole('button', { name: 'Make new ones' }).click()
  const dialog = page.getByRole('dialog', { name: 'Make new backup codes?' })
  await dialog.getByLabel('Current password').fill(mia.password)
  await dialog.getByRole('button', { name: 'Use a recovery code instead' }).click()
  await dialog.getByRole('textbox', { name: 'Recovery code' }).fill(recoveryCodes[4]!)
  await dialog.getByRole('button', { name: 'Make new ones' }).click()
  const fresh = page.getByRole('dialog', { name: 'Your backup codes' })
  await expect(fresh).toBeVisible()
  const next = (await fresh.getByRole('listitem').allTextContents()).map(
    (text) => RECOVERY.exec(text)![0],
  )
  expect(next).toHaveLength(10)
  expect(next).not.toContain(recoveryCodes[4])
  recoveryCodes = next
  await fresh.getByRole('checkbox').click()
  await fresh.getByRole('button', { name: 'Done' }).click()
  await expect(line).toContainText('10 backup codes left')
})

test('turn it off: password and a code are needed', async () => {
  const line = await openLine(page, 'you.twoStep')
  await line.getByRole('button', { name: 'Stop asking for it' }).click()
  const dialog = page.getByRole('dialog', { name: 'Stop asking for the code?' })
  await expect(dialog).toContainText('the workspaces that want the code will stay closed to you')
  await dialog.getByLabel('Current password').fill(mia.password)
  await dialog.getByRole('button', { name: 'Use a recovery code instead' }).click()
  await dialog.getByRole('textbox', { name: 'Recovery code' }).fill(recoveryCodes[0]!)
  await dialog.getByRole('button', { name: 'Stop asking' }).click()
  await expect(line).toContainText("We don't ask for it")
  await expect(line.getByRole('button', { name: 'Turn on the code' })).toBeVisible()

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

  const admin = await browser.newContext()
  await signInAdmin(admin.request)
  const adminPage = await admin.newPage()
  await adminPage.goto('/settings/server/users')
  // The administrator's own account offers no reset.
  const own = await openAccount(adminPage, ada.name)
  await expect(own).toContainText('This is you.')
  await expect(own.getByRole('button', { name: 'Lost their phone' })).toHaveCount(0)
  const account = await openAccount(adminPage, noor.name)
  await expect(account).toContainText('Also signs in with a code from their phone.')

  await account.getByRole('button', { name: 'Lost their phone' }).click()
  const dialog = adminPage.getByRole('dialog', { name: 'Did Noor Okafor lose their phone?' })
  await expect(dialog).toContainText('they can sign in with the password and turn on a new one')

  // The administrator proves who they are first, with their own password.
  await dialog.getByRole('button', { name: 'Remove the code' }).click()
  await expect(dialog.getByText('Enter your own password.')).toBeVisible()
  await dialog.getByLabel('Your password').fill('not-my-password')
  await dialog.getByRole('button', { name: 'Remove the code' }).click()
  await expect(dialog.getByRole('alert')).toContainText("password isn't right")
  await dialog.getByLabel('Your password').fill(ada.password)
  await dialog.getByRole('button', { name: 'Remove the code' }).click()
  await expect(
    adminPage.getByText('Noor Okafor now signs in with the password.', { exact: true }),
  ).toBeVisible()
  await expect(account).not.toContainText('Also signs in with a code from their phone.')

  // Noor was signed out everywhere, and signs in with the password alone.
  expect((await noorContext.request.get('/api/v1/auth/me')).status()).toBe(401)
  const login = await admin.request.post('/api/v1/auth/login', {
    data: { email: noor.email, password: noor.password },
  })
  expect(login.status()).toBe(200)
  await noorContext.close()
  await admin.close()
})

test('an administrator with two-step verification adds a code to a reset and to a provider', async ({
  browser,
}) => {
  const pia: Person = { name: 'Pia Costa', email: 'pia@example.com', password: 'pia-password-1' }
  const owner = await browser.newContext()
  await signInAdmin(owner.request)
  const users = (await (await owner.request.get('/api/v1/instance/users')).json()) as {
    id: string
    email: string
  }[]
  const miaId = users.find((user) => user.email === mia.email)!.id
  expect(
    (
      await owner.request.patch(`/api/v1/instance/users/${miaId}`, {
        data: { is_instance_admin: true },
      })
    ).ok(),
  ).toBe(true)
  const workspaces = (await (await owner.request.get('/api/v1/workspaces')).json()) as {
    id: string
    slug: string
  }[]
  await addMember(
    owner.request,
    browser,
    workspaces.find((w) => w.slug === 'security-lab')!.id,
    pia,
  )
  const piaContext = await signedIn(browser, pia)
  await enrolThroughApi(piaContext.request, pia.password)
  await piaContext.close()
  await owner.close()

  const adminContext = await signedIn(browser, mia)
  const { recoveryCodes: codes } = await enrolThroughApi(adminContext.request, mia.password)
  const adminPage = await adminContext.newPage()
  backend('age_confirmation.py', mia.email)

  // Her own password and a code: the reset asks for both, and a wrong code is explained.
  await adminPage.goto('/settings/server/users')
  const account = await openAccount(adminPage, pia.name)
  await account.getByRole('button', { name: 'Lost their phone' }).click()
  const dialog = adminPage.getByRole('dialog', { name: 'Did Pia Costa lose their phone?' })
  await dialog.getByLabel('Your password').fill(mia.password)
  await codeField(dialog).fill('000000')
  await expect(dialog.getByText("That code isn't right")).toBeVisible()
  await dialog.getByRole('button', { name: 'Use a recovery code instead' }).click()
  await dialog.getByRole('textbox', { name: 'Recovery code' }).fill(codes[0]!)
  await dialog.getByRole('button', { name: 'Remove the code' }).click()
  await expect(
    adminPage.getByText('Pia Costa now signs in with the password.', { exact: true }),
  ).toBeVisible()

  // Saving an identity provider asks for a fresh code too, then goes on by itself.
  backend('age_confirmation.py', mia.email)
  await adminPage.goto('/settings/server/users?open=server.ssoDetails')
  const details = await openLine(adminPage, 'server.ssoDetails')
  await details.getByRole('button', { name: 'Add a company sign-in' }).click()
  const form = adminPage.getByRole('dialog', { name: 'Add a company sign-in' })
  await form.getByRole('textbox', { name: 'Name on the button' }).fill('Guarded IdP')
  await form.getByRole('textbox', { name: 'Address (issuer)' }).fill(OIDC_URL)
  await form.getByRole('textbox', { name: 'Client ID' }).fill('syna-guarded')
  await form.getByLabel('Client secret').fill('guarded-secret')
  await form.getByRole('button', { name: 'Save' }).click()
  const confirm = adminPage.getByRole('dialog', { name: "Confirm it's you" })
  await confirm.getByRole('button', { name: 'Use a recovery code instead' }).click()
  await confirm.getByRole('textbox', { name: 'Recovery code' }).fill(codes[1]!)
  await confirm.getByRole('button', { name: 'Confirm and continue' }).click()
  await expect(details.getByText('Guarded IdP').first()).toBeVisible()

  // Granting instance administration asks for a fresh code too, then goes on by itself.
  backend('age_confirmation.py', mia.email)
  await adminPage.goto('/settings/server/users')
  await openAccount(adminPage, pia.name)
  await account.getByRole('button', { name: 'Let them run the server' }).click()
  const grant = adminPage.getByRole('dialog', { name: 'Let Pia Costa run the server?' })
  await grant.getByRole('button', { name: 'Yes, they run the server' }).click()
  const second = adminPage.getByRole('dialog', { name: "Confirm it's you" })
  await second.getByRole('button', { name: 'Use a recovery code instead' }).click()
  await second.getByRole('textbox', { name: 'Recovery code' }).fill(codes[2]!)
  await second.getByRole('button', { name: 'Confirm and continue' }).click()
  await expect(adminPage.getByText('Pia Costa now runs the server.', { exact: true })).toBeVisible()
  const piaUser = (await (await adminContext.request.get('/api/v1/instance/users')).json()) as {
    id: string
    email: string
  }[]
  await adminContext.request.patch(
    `/api/v1/instance/users/${piaUser.find((user) => user.email === pia.email)!.id}`,
    { data: { is_instance_admin: false } },
  )

  // Leave the instance as the single sign-on tests expect it.
  const providers = (await (
    await adminContext.request.get('/api/v1/instance/identity-providers')
  ).json()) as {
    id: string
  }[]
  for (const provider of providers) {
    await adminContext.request.delete(`/api/v1/instance/identity-providers/${provider.id}`)
  }
  await adminContext.close()
})
