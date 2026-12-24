import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import {
  addMember,
  backend,
  codeField,
  createWorkspace,
  enrolThroughApi,
  enrolThroughScreens,
  signedIn,
  signInAdmin,
} from './support'
import type { Person } from './support'

// A workspace that requires two-step verification, from the admin who turns it on to the member
// who is held at the door, enrols, and walks in at the page they wanted.
test.describe.configure({ mode: 'serial' })

const olga: Person = { name: 'Olga Gate', email: 'olga@example.com', password: 'gate-keeper-1' }
const bob: Person = { name: 'Bob Gate', email: 'bob.gate@example.com', password: 'gate-crasher-1' }
const WORKSPACE = 'gate-lab'
const PROJECT_PAGE = `/w/${WORKSPACE}/p/general`

let olgaRecovery: string[] = []
let workspaceId: string
let olgaContext: BrowserContext
let bobContext: BrowserContext
let olgaPage: Page
let bobPage: Page

test.beforeAll(async ({ browser }) => {
  const admin = await browser.newContext()
  await signInAdmin(admin.request)
  const workspace = await createWorkspace(admin.request, 'Gate Lab', WORKSPACE)
  workspaceId = workspace.id
  await addMember(admin.request, browser, workspace.id, olga, 'admin')
  await addMember(admin.request, browser, workspace.id, bob)
  olgaContext = await signedIn(browser, olga)
  // The admin who requires it has to satisfy it herself first.
  olgaRecovery = (await enrolThroughApi(olgaContext.request, olga.password)).recoveryCodes
  olgaPage = await olgaContext.newPage()
  bobContext = await signedIn(browser, bob)
  bobPage = await bobContext.newPage()
  await bobPage.goto(PROJECT_PAGE)
  await admin.close()
})

test.afterAll(async () => {
  await olgaContext?.close()
  await bobContext?.close()
})

test('an admin without two-step herself is asked to turn it on first', async ({ browser }) => {
  const admin = await browser.newContext()
  await signInAdmin(admin.request)
  const page = await admin.newPage()
  await page.goto(`/settings/w/${WORKSPACE}/general`)
  await expect(page.getByRole('switch', { name: 'Require two-step verification' })).toBeDisabled()
  await expect(page.getByText('Your turn first.')).toBeVisible()
  await page.getByRole('link', { name: 'Turn it on in your account' }).click()
  await expect(page).toHaveURL(/\/settings\/you\/security$/)
  await admin.close()
})

test('the admin turns the requirement on, knowing what it does', async () => {
  await expect(bobPage.getByRole('heading', { name: 'General', level: 1 })).toBeVisible()

  await olgaPage.goto(`/settings/w/${WORKSPACE}/general`)
  const requirement = olgaPage.getByRole('switch', { name: 'Require two-step verification' })
  await expect(
    olgaPage.getByText("Members who haven't turned on two-step verification"),
  ).toBeVisible()
  await requirement.click()
  const confirm = olgaPage.getByRole('dialog', { name: 'Require two-step verification?' })
  await expect(confirm).toContainText('loses access to this workspace until they turn it on')
  await confirm.getByRole('button', { name: 'Require it' }).click()
  await expect(requirement).toBeChecked()
})

test('a member inside is met by an explanation, not by errors', async () => {
  const settingsPath = `/api/v1/workspaces/${workspaceId}/settings`
  const settings = await olgaContext.request.get(settingsPath)
  expect(settings.ok()).toBe(true)
  if (!(await settings.json()).require_two_step) {
    await expect(bobPage.getByRole('heading', { name: 'General', level: 1 })).toBeVisible()
    const enabled = await olgaContext.request.patch(settingsPath, {
      data: { require_two_step: true },
    })
    expect(enabled.ok()).toBe(true)
  }
  // The workspace access change reaches the already open page.
  await expect(
    bobPage.getByRole('heading', { name: 'Gate Lab asks for two-step verification' }),
  ).toBeVisible()
  await expect(bobPage).toHaveURL(new RegExp(`${PROJECT_PAGE}$`))
  await expect(bobPage.getByRole('alert')).toHaveCount(0)

  // Other workspaces stay usable.
  await bobPage.getByRole('link', { name: 'Go to my workspace' }).click()
  await expect(
    bobPage.getByRole('heading', { name: /^Good (morning|afternoon|evening), Bob/ }),
  ).toBeVisible()
})

test('turning it on returns to the page that was wanted', async () => {
  await bobPage.goto(PROJECT_PAGE)
  await expect(
    bobPage.getByRole('heading', { name: 'Gate Lab asks for two-step verification' }),
  ).toBeVisible()
  await bobPage.getByRole('link', { name: 'Turn on two-step verification' }).click()
  await expect(bobPage).toHaveURL(
    /\/settings\/you\/security\?setup=1&next=%2Fw%2Fgate-lab%2Fp%2Fgeneral/,
  )
  await expect(bobPage.getByRole('dialog', { name: 'Turn on two-step verification' })).toBeVisible()

  await enrolThroughScreens(bobPage, bob.password)
  await expect(bobPage).toHaveURL(new RegExp(`${PROJECT_PAGE}$`))
  await expect(bobPage.getByRole('heading', { name: 'General', level: 1 })).toBeVisible()
})

test('turning the requirement off asks the admin for a fresh code', async () => {
  backend('age_confirmation.py', olga.email)
  await olgaPage.goto(`/settings/w/${WORKSPACE}/general`)
  const requirement = olgaPage.getByRole('switch', { name: 'Require two-step verification' })
  await expect(requirement).toBeChecked()
  await requirement.click()

  const confirm = olgaPage.getByRole('dialog', { name: "Confirm it's you" })
  await codeField(confirm).fill('000000')
  await expect(confirm.getByText("That code isn't right")).toBeVisible()
  await confirm.getByRole('button', { name: 'Use a recovery code instead' }).click()
  await confirm.getByRole('textbox', { name: 'Recovery code' }).fill(olgaRecovery[0]!)
  await confirm.getByRole('button', { name: 'Confirm and continue' }).click()

  // The very same change went through.
  await expect(requirement).not.toBeChecked()
  await expect(
    olgaPage.getByText('Two-step verification is no longer required', { exact: true }),
  ).toBeVisible()
})
