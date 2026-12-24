import { expect, test } from '@playwright/test'
import type { Browser, BrowserContext, Page } from '@playwright/test'
import { watchConsole } from './support'
import { goTo } from './palette'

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
  await context?.close()
})

async function signIn(target: Page, person: { email: string; password: string }) {
  await target.getByRole('textbox', { name: 'Email' }).fill(person.email)
  await target.getByLabel('Password', { exact: true }).fill(person.password)
  await target.getByRole('button', { name: 'Sign in', exact: true }).click()
}

async function openUserMenu(target: Page) {
  await target.getByRole('button', { name: /^Account menu:/ }).click()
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
  const me = await page.request.get('/api/v1/auth/me')
  expect(me.ok()).toBe(true)
  const personal = (await me.json()).workspaces.find(
    (item: { kind: string }) => item.kind === 'personal',
  )
  expect(personal).toBeDefined()
  await expect(page).toHaveURL(new RegExp(`/w/${personal.slug}$`))
  await expect(
    page.getByRole('heading', { name: /^Good (morning|afternoon|evening), Ada/ }),
  ).toBeVisible()
  // Nobody to invite in a personal workspace, and no roles on show.
  await expect(page.getByRole('region', { name: 'First steps' })).toBeVisible()
  await expect(page.getByText('Invite your team')).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'People' })).toHaveCount(0)
  await expect(
    page.getByRole('button', { name: /Switch workspace.*All workspaces/i }),
  ).toBeVisible()

  // Setup is now closed.
  await page.goto('/setup')
  await expect(page).not.toHaveURL(/\/setup$/)
})

test('sign out, refused sign in, and sign in back to the page asked for', async () => {
  const consoleProblems = watchConsole(page)
  await openUserMenu(page)
  await page.getByRole('menuitem', { name: 'Sign out' }).click()
  await expect(page).toHaveURL(/\/login$/)

  await page.goto('/settings/you/tokens')
  await expect(page).toHaveURL(/\/login\?next=%2Fsettings%2Fyou%2Ftokens$/)

  await signIn(page, { email: ada.email, password: 'wrong-password' })
  await expect(page.getByRole('alert')).toContainText("That email and password don't match")

  await signIn(page, ada)
  await expect(page).toHaveURL(/\/settings\/you\/tokens$/)
  await expect(page.getByRole('heading', { name: 'Tokens and agents' })).toBeVisible()
  // Signing out and in again logs nothing the app did wrong.
  expect(consoleProblems).toEqual([])
})

test('create a company workspace and a project in it', async () => {
  await page.goto('/')
  await page.getByRole('button', { name: /Switch workspace/ }).click()
  await page.getByRole('menuitem', { name: 'New workspace' }).click()
  const workspaceDialog = page.getByRole('dialog', { name: 'Create a company workspace' })
  await workspaceDialog.getByRole('textbox', { name: 'Workspace name' }).fill('Acme Corp')
  await workspaceDialog.getByRole('button', { name: 'Create workspace' }).click()

  await expect(page).toHaveURL(/\/w\/acme-corp$/)
  const steps = page.getByRole('region', { name: 'First steps' })
  await steps.getByText('Do it when you like').click()
  await expect(steps.getByRole('heading', { name: 'Invite your team' })).toBeVisible()
  await page.getByRole('button', { name: 'Only Acme Corp', exact: true }).click()
  await expect(page.getByRole('button', { name: /current: Acme Corp/ })).toBeVisible()

  // The sidebar and the first steps both start a project: either opens the same dialog.
  await page.getByRole('button', { name: 'New project' }).first().click()
  const projectDialog = page.getByRole('dialog', { name: 'New project' })
  await projectDialog.getByRole('button', { name: 'Blank project' }).click()
  await projectDialog.getByRole('textbox', { name: 'Project name' }).fill('Atlas')
  await projectDialog.getByRole('radio', { name: /Only people you add/ }).check()
  await projectDialog
    .getByLabel('Default confidentiality level')
    .selectOption({ label: 'Restricted' })
  // How extracted facts are used waits for the project's settings: there are no sources yet.
  await expect(projectDialog.getByRole('radio', { name: /Review them first/ })).toHaveCount(0)
  await projectDialog.getByRole('button', { name: 'Create project' }).click()

  await expect(page).toHaveURL(/\/w\/acme-corp\/p\/atlas$/)
  await expect(page.getByRole('heading', { name: 'Atlas', level: 1 })).toBeVisible()
  await expect(page.getByText('Private', { exact: true })).toBeVisible()
  await expect(page.getByText('Restricted', { exact: true })).toBeVisible()
  // Only what differs from the defaults: facts are used right away, so nothing says it.
  await expect(page.getByText('Facts reviewed first')).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Atlas' })).toHaveAttribute('aria-current', 'page')
})

async function createInvite(email: string): Promise<string> {
  await page.goto('/settings/w/acme-corp/people')
  await page.getByRole('button', { name: 'Invite people' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('textbox', { name: 'Email' }).fill(email)
  await dialog.getByRole('radio', { name: /^Write/ }).check()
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
  await expect(
    bobPage.getByRole('heading', { name: /^Good (morning|afternoon|evening), Bob/ }),
  ).toBeVisible()
  // Editors don't invite people: their first steps stay about contributing.
  await expect(bobPage.getByRole('region', { name: 'First steps' })).toBeVisible()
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
  await expect(page.getByRole('cell', { name: /^Bob Marley/ })).toBeVisible()
})

test('create an access token, use it, and revoke it', async ({ request }) => {
  await page.goto('/settings/you/tokens')
  await expect(page.getByRole('heading', { name: 'No tokens yet' })).toBeVisible()
  await page.getByRole('button', { name: 'Create token' }).click()

  const dialog = page.getByRole('dialog', { name: 'Create an access token' })
  await dialog.getByRole('textbox', { name: 'Name' }).fill('Laptop script')
  await dialog.getByLabel('Workspace', { exact: true }).selectOption({ label: 'Acme Corp' })
  await dialog.getByRole('radio', { name: 'Only some projects' }).click()
  await expect(dialog.getByRole('status', { name: 'What they get' })).toContainText('Atlas')
  await dialog.getByRole('checkbox', { name: 'Atlas' }).click()
  await expect(dialog.getByRole('status', { name: 'What they get' })).toContainText(
    /They can read .*Atlas/,
  )
  await dialog.getByRole('radio', { name: 'Internal' }).click()
  await dialog.getByRole('radio', { name: '30 days' }).click()
  await dialog.getByRole('button', { name: 'Review' }).click()
  const review = page.getByRole('dialog', { name: 'Review before you create' })
  await expect(review.getByRole('heading', { name: 'It will never be able to' })).toBeVisible()
  await review.getByRole('button', { name: 'Create token' }).click()

  const shown = page.getByRole('dialog', { name: 'Your new token' })
  const token = await shown.getByRole('textbox', { name: 'Access token' }).inputValue()
  expect(token).toMatch(/^syna_pat_/)
  await shown.getByRole('button', { name: "I've copied it" }).click()

  const row = page.getByRole('listitem').filter({ hasText: 'Laptop script' })
  await expect(row).toContainText(
    "Reads in Acme Corp, only the project Atlas, up to Internal. Can't change anything.",
  )

  const auth = { Authorization: `Bearer ${token}` }
  expect((await request.get('/api/v1/auth/me', { headers: auth })).status()).toBe(200)

  await row.getByRole('button', { name: 'Laptop script', exact: true }).click()
  await row.getByRole('button', { name: 'Revoke Laptop script' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Revoke token' }).click()
  await expect(page.getByRole('heading', { name: 'No tokens yet' })).toBeVisible()
  expect((await request.get('/api/v1/auth/me', { headers: auth })).status()).toBe(401)
})

test('an expired session sends to sign in, and back to the same page', async () => {
  await page.goto('/w/acme-corp')
  await expect(
    page.getByRole('heading', { name: /^Good (morning|afternoon|evening), Ada/ }),
  ).toBeVisible()
  // Let the home finish loading, so that the first request without a session is the click.
  await page.waitForLoadState('networkidle')
  await context.clearCookies()

  // A link of the sidebar: the palette would ask the server while typing.
  await page
    .getByRole('complementary', { name: 'Workspace' })
    .getByRole('link', { name: 'General', exact: true })
    .click()
  await expect(page).toHaveURL(/\/login\?next=%2Fw%2Facme-corp%2Fp%2Fgeneral$/)
  await signIn(page, ada)
  await expect(page).toHaveURL(/\/w\/acme-corp\/p\/general$/)
})

// --- Administration -----------------------------------------------------------

function memberRow(name: string) {
  return page.getByRole('row', { name: new RegExp(name) })
}

async function memberAction(name: string, action: string) {
  await page.getByRole('button', { name: `Actions for ${name}` }).click()
  await page.getByRole('menuitem', { name: action }).click()
}

test('workspace settings open from the palette, people first', async () => {
  await page.goto('/w/acme-corp')
  await goTo(page, 'Settings')
  await expect(page).toHaveURL(/\/settings\/w\/acme-corp\/general$/)
  await expect(page.getByRole('heading', { name: 'General', level: 1 })).toBeVisible()

  const index = page.getByRole('navigation', { name: 'Settings index' })
  await index.getByRole('link', { name: 'People' }).click()
  await expect(page).toHaveURL(/\/settings\/w\/acme-corp\/people$/)
  await expect(page.getByText('What roles and clearances mean')).toBeVisible()
})

test('change the role and clearance of a member', async () => {
  await page.goto('/settings/w/acme-corp/people')
  await page.waitForLoadState('networkidle')
  await memberAction('Bob Marley', 'Change role or clearance')
  const dialog = page.getByRole('dialog', { name: 'Role and clearance of Bob Marley' })
  // Each role is explained in plain words before it is given.
  await expect(dialog.getByText(/Reads, searches and asks questions/)).toBeVisible()
  await dialog.getByRole('radio', { name: /^Read/ }).check()
  await dialog.getByText('Advanced', { exact: true }).click()
  await dialog.getByLabel('Clearance', { exact: true }).selectOption({ label: 'Restricted' })
  await dialog.getByRole('button', { name: 'Save' }).click()

  await expect(dialog).toBeHidden()
  await expect(memberRow('Bob Marley')).toContainText('Viewer')
  await expect(memberRow('Bob Marley')).toContainText('Restricted')
})

test('suspend a member, then reactivate them', async () => {
  await memberAction('Bob Marley', 'Suspend')
  const suspend = page.getByRole('dialog', { name: 'Suspend Bob Marley?' })
  await expect(suspend).toContainText('access tokens for this workspace are revoked')
  await suspend.getByRole('button', { name: 'Suspend' }).click()
  await expect(memberRow('Bob Marley')).toContainText('Suspended')

  await memberAction('Bob Marley', 'Reactivate')
  await page.getByRole('dialog').getByRole('button', { name: 'Reactivate' }).click()
  await expect(memberRow('Bob Marley')).not.toContainText('Suspended')
})

test('invite several people at once, then withdraw an invitation', async () => {
  await page.getByRole('button', { name: 'Invite people' }).click()
  const dialog = page.getByRole('dialog')
  await dialog
    .getByRole('textbox', { name: 'Emails' })
    .fill('dan@example.com, eve@example.com\nbob@example.com')
  await dialog.getByRole('radio', { name: /^Read/ }).check()
  await dialog.getByText('Advanced', { exact: true }).click()
  await dialog.getByLabel('Clearance', { exact: true }).selectOption({ label: 'Public' })
  await expect(dialog.getByRole('status', { name: 'What they get' })).toContainText('Atlas')
  await dialog.getByRole('checkbox', { name: 'Atlas' }).click()
  await expect(dialog.getByRole('status', { name: 'What they get' })).toContainText(
    /They can read .*Atlas/,
  )
  await dialog.getByRole('button', { name: 'Create 3 invitations' }).click()

  await expect(dialog.getByRole('heading', { name: '2 invitations ready' })).toBeVisible()
  await expect(dialog.getByRole('textbox', { name: 'dan@example.com' })).toHaveValue(/\/invite\//)
  await expect(dialog).toContainText('Already a member, so not invited: bob@example.com.')
  await dialog.getByRole('button', { name: 'Done' }).click()

  const dan = page.getByRole('row', { name: /dan@example\.com/ })
  await expect(dan).toContainText('Viewer')
  await expect(dan).toContainText('+ 1 project')
  await dan.getByRole('button', { name: 'Withdraw the invitation for dan@example.com' }).click()
  const confirm = page.getByRole('dialog', { name: 'Withdraw the invitation for dan@example.com?' })
  await expect(confirm).toContainText('The link stops working at once')
  await confirm.getByRole('button', { name: 'Withdraw invitation' }).click()
  await expect(dan).toHaveCount(0)
  await expect(page.getByRole('row', { name: /eve@example\.com/ })).toBeVisible()
})

test('add a confidentiality level and rename it', async () => {
  await page.goto('/settings/w/acme-corp/levels')
  await page.waitForLoadState('networkidle')
  await expect(page.getByText(/order of existing levels can't change/)).toBeVisible()
  await page.getByRole('button', { name: 'Add a level' }).click()
  const add = page.getByRole('dialog', { name: 'Add a confidentiality level' })
  await add.getByRole('textbox', { name: 'Name' }).fill('Board only')
  await expect(add.getByLabel('Position')).toHaveValue('40')
  await add.getByRole('button', { name: 'Add level' }).click()

  const list = page.getByRole('list', { name: /from the most open/ })
  await expect(list.getByRole('listitem').last()).toContainText('Board only')

  await page.getByRole('button', { name: 'Edit the level Board only' }).click()
  const edit = page.getByRole('dialog', { name: 'Edit “Board only”' })
  await edit.getByRole('textbox', { name: 'Name' }).fill('Board')
  await edit.getByRole('button', { name: 'Save' }).click()
  await expect(list.getByRole('listitem').last()).toContainText('Board')
  await expect(list.getByRole('listitem').last()).toContainText('1 of 2 active members')
})

test('change the settings and the members of a project', async () => {
  // Projects are listed under "All projects"; their Settings tab leads to them in Settings.
  await page.goto('/w/acme-corp/projects')
  await page
    .getByRole('table', { name: 'All projects' })
    .getByRole('link', { name: 'Atlas' })
    .click()
  await page
    .getByRole('navigation', { name: 'Sections of Atlas' })
    .getByRole('button', { name: 'More' })
    .click()
  await page.getByRole('menuitem', { name: 'Settings' }).click()
  await expect(page).toHaveURL(/\/settings\/w\/acme-corp\/p\/atlas$/)

  // Opening a private project shows who gains access before it happens.
  await page.getByRole('radio', { name: /^Everyone in/ }).check()
  await page.getByRole('radio', { name: /Use them right away/ }).check()
  await page.getByLabel('Default confidentiality level').selectOption({ label: 'Internal' })
  await page.getByRole('button', { name: 'Save changes' }).click()
  const open = page.getByRole('dialog', { name: 'Open “Atlas” to the whole workspace?' })
  await expect(open).toContainText('1 more person will be able to open this project')
  await expect(open).toContainText('Bob Marley')
  await open.getByRole('button', { name: 'Open to everyone' }).click()
  await expect(open).toBeHidden()

  await page.getByRole('radio', { name: /^Only people you add/ }).check()
  await page.getByRole('button', { name: 'Save changes' }).click()
  const close = page.getByRole('dialog', { name: 'Make “Atlas” private?' })
  await expect(close).toContainText('1 person will lose access to this project at once')
  await close.getByRole('button', { name: 'Make it private' }).click()
  await expect(close).toBeHidden()

  await page.getByRole('button', { name: 'Add a member' }).click()
  const add = page.getByRole('dialog', { name: 'Add someone to Atlas' })
  await add
    .getByLabel('Person', { exact: true })
    .selectOption({ label: 'Bob Marley (bob@example.com)' })
  await add.getByLabel('Role in this project').selectOption({ label: 'Editor' })
  await add.getByRole('button', { name: 'Add to project' }).click()
  await expect(page.getByLabel('Role of Bob Marley in this project')).toHaveValue('editor')
})

test('the access overview answers both questions', async () => {
  await page.goto('/settings/w/acme-corp/access')
  await page
    .getByLabel('Person', { exact: true })
    .selectOption({ label: 'Bob Marley (bob@example.com)' })
  await expect(
    page.getByRole('heading', { name: 'Bob Marley can open 2 of 2 projects' }),
  ).toBeVisible()
  await expect(page.getByText(/As Viewer, they see content in these projects up to/)).toBeVisible()

  await page.getByRole('tab', { name: 'Who can see this project?' }).click()
  await page.getByLabel('Project', { exact: true }).selectOption({ label: 'Atlas' })
  await expect(page.getByRole('heading', { name: '2 people can open Atlas' })).toBeVisible()
  const bob = page.getByRole('row', { name: /Bob Marley/ })
  await expect(bob).toContainText('Editor')
  await expect(bob).toContainText('Restricted')
})

test('the activity log reads as sentences and filters by action', async () => {
  await page.goto('/settings/w/acme-corp/activity')
  await expect(
    page.getByText('Ada Lovelace changed the role of bob@example.com from Editor to Viewer'),
  ).toBeVisible()
  await expect(page.getByText('Ada Lovelace invited dan@example.com as Viewer')).toBeVisible()

  await page.getByLabel('What happened').selectOption({ label: 'Role changed' })
  await expect(page.getByText('Ada Lovelace invited dan@example.com as Viewer')).toHaveCount(0)
  await expect(
    page.getByText('Ada Lovelace changed the role of bob@example.com from Editor to Viewer'),
  ).toBeVisible()

  await page.getByLabel('Who did it').selectOption({ label: 'Bob Marley' })
  await expect(page.getByRole('heading', { name: 'Nothing matches these filters' })).toBeVisible()
})

test('model settings: the test button explains an unconfigured provider', async () => {
  await page.goto('/settings/w/acme-corp/models')
  const answers = page.getByRole('region', { name: 'Answers model' })
  await answers.getByLabel('Provider').selectOption({ label: 'OpenAI-compatible' })
  await answers.getByRole('textbox', { name: 'Model' }).fill('test-model')
  await answers.getByRole('textbox', { name: /Base URL/ }).fill('http://127.0.0.1:9/v1')
  await answers.getByRole('button', { name: 'Save' }).click()
  await expect(answers.getByText('The address must start with https://.')).toBeVisible()

  // A private address the instance does not allow is refused by the server.
  await answers.getByRole('textbox', { name: /Base URL/ }).fill('https://10.0.0.1/v1')
  await answers.getByRole('button', { name: 'Save' }).click()
  await expect(answers.getByText(/Syna can't connect to this address/)).toBeVisible()

  // The e2e stack allows 127.0.0.1, where nothing answers.
  await answers.getByRole('textbox', { name: /Base URL/ }).fill('https://127.0.0.1:9/v1')
  await answers.getByRole('button', { name: 'Save' }).click()
  await expect(answers.getByText('Set for this workspace')).toBeVisible()

  // No key for this address: the test says so in plain words.
  await answers.getByRole('button', { name: 'Test' }).click()
  await expect(answers.getByRole('alert')).toContainText('This model has no API key')

  await answers.getByLabel('API key').fill('sk-not-a-real-key')
  await answers.getByRole('button', { name: 'Save' }).click()
  await expect(answers.getByText(/A key is saved for this workspace/)).toBeVisible()
  await answers.getByRole('button', { name: 'Test' }).click()
  await expect(answers.getByRole('alert')).toContainText("Syna can't reach the provider", {
    timeout: 20_000,
  })

  await answers.getByRole('button', { name: 'Use the server default' }).click()
  await expect(answers.getByText('Set for this workspace')).toHaveCount(0)
})

test('rename the workspace', async () => {
  await page.goto('/settings/w/acme-corp/general')
  await page.getByRole('textbox', { name: 'Workspace name' }).fill('Acme Corporation')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(
    page.getByRole('navigation', { name: 'Settings index' }).getByRole('link', {
      name: /^Acme Corporation/,
    }),
  ).toBeVisible()
})

test('instance admin: deactivate and reactivate an account', async () => {
  await page.goto('/w/acme-corp')
  await goTo(page, 'Instance admin')
  await expect(page).toHaveURL(/\/settings\/server\/users$/)
  await expect(page.getByRole('heading', { name: 'Users', level: 1 })).toBeVisible()
  await expect(page.getByText(/gives no access to the content of any workspace/)).toBeVisible()

  const bob = page.getByRole('row', { name: /Bob Marley/ })
  await bob.getByRole('button', { name: 'Actions for Bob Marley' }).click()
  await page.getByRole('menuitem', { name: 'Deactivate account' }).click()
  const deactivate = page.getByRole('dialog', { name: 'Deactivate the account of Bob Marley?' })
  await expect(deactivate).toContainText('all their access tokens are revoked')
  await deactivate.getByRole('button', { name: 'Deactivate' }).click()
  await expect(bob).toContainText('Deactivated')

  await bob.getByRole('button', { name: 'Actions for Bob Marley' }).click()
  await page.getByRole('menuitem', { name: 'Reactivate account' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Reactivate' }).click()
  await expect(bob).toContainText('Active')
  await expect(bob).not.toContainText('Deactivated')
})

test('instance status says what needs attention', async () => {
  await page
    .getByRole('navigation', { name: 'Settings index' })
    .getByRole('link', {
      name: 'Status',
    })
    .click()
  await expect(page.getByRole('heading', { name: 'Status', level: 1 })).toBeVisible()
  // The end-to-end stack runs one worker, for uploads and imports.
  await expect(page.getByText(/1 worker running, last heard from/)).toBeVisible()
  await expect(page.getByText(/No worker is running/)).toHaveCount(0)
  await expect(page.getByRole('heading', { name: 'Database' })).toBeVisible()
})
