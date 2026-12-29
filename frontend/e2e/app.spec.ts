import { expect, test } from '@playwright/test'
import type { Browser, BrowserContext, Locator, Page } from '@playwright/test'
import { openAccount, openLine, settingLine, watchConsole } from './support'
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
  await expect(page.getByRole('heading', { name: 'Agents and apps' })).toBeVisible()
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

/** The lines of who is in the workspace, and of who was invited. */
const personLine = (name: string) =>
  page.locator('[data-line^="person:"]').filter({ hasText: name })
const inviteLine = (email: string) =>
  page.locator('[data-line^="invite:"]').filter({ hasText: email })
/** Opens a line known by the words on it. */
const openFound = async (line: Locator) => openLine(page, (await line.getAttribute('data-line'))!)

async function createInvite(email: string): Promise<string> {
  await page.goto('/settings/w/acme-corp/people')
  await page.getByRole('button', { name: 'Invite someone' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('textbox', { name: 'Email' }).fill(email)
  await dialog.getByRole('radio', { name: 'Write' }).click()
  // The dialog grows as the projects and the levels arrive: the button must not move.
  await page.waitForLoadState('networkidle')
  await dialog.getByRole('button', { name: 'Send the invite' }).click()
  const link = await dialog.getByRole('textbox', { name: `Link for ${email}` }).inputValue()
  await dialog.getByRole('button', { name: 'Done' }).click()
  return link
}

test('invite a second person, who joins from another browser', async ({ browser }) => {
  const link = await createInvite(bob.email)
  expect(link).toMatch(/\/invite\//)
  await expect(inviteLine(bob.email)).toBeVisible()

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
  await expect(personLine('Bob Marley')).toBeVisible()
})

test('make a key, use it, and disconnect it', async ({ request }) => {
  await page.goto('/settings/you/tokens?open=you.newKey')
  await expect(settingLine(page, 'you.apps')).toContainText('None yet')
  await settingLine(page, 'you.newKey').getByRole('button', { name: 'Make' }).click()

  const dialog = page.getByRole('dialog', { name: 'Make a key' })
  await dialog.getByRole('textbox', { name: 'Where you will use it' }).fill('Laptop script')
  await dialog.getByLabel('In which workspace').selectOption({ label: 'Acme Corp' })
  await dialog.getByRole('radio', { name: 'Only some' }).click()
  await dialog.getByRole('checkbox', { name: 'Atlas' }).click()
  await dialog.getByRole('radio', { name: 'Internal' }).click()
  await dialog.getByRole('radio', { name: 'In 30 days' }).click()
  await expect(dialog.getByText("It won't be able to write", { exact: false })).toBeVisible()
  await dialog.getByRole('button', { name: 'Make the key' }).click()

  const shown = page.getByRole('dialog', { name: '“Laptop script” is ready' })
  const token = await shown.getByRole('textbox', { name: 'The key' }).inputValue()
  expect(token).toMatch(/^syna_pat_/)
  await shown.getByRole('button', { name: 'Done' }).click()

  const listed = page.locator('[data-line^="app:"]').filter({ hasText: 'Laptop script' })
  await expect(listed).toContainText('Reads only in Atlas, up to Internal')

  const auth = { Authorization: `Bearer ${token}` }
  expect((await request.get('/api/v1/auth/me', { headers: auth })).status()).toBe(200)

  const app = await openFound(listed)
  await app.getByRole('button', { name: 'Disconnect' }).click()
  await page
    .getByRole('dialog', { name: 'Disconnect Laptop script?' })
    .getByRole('button', { name: 'Disconnect' })
    .click()
  await expect(settingLine(page, 'you.apps')).toContainText('None yet')
  expect((await request.get('/api/v1/auth/me', { headers: auth })).status()).toBe(401)
})

test('an expired session sends to sign in, and back to the same page', async () => {
  // The drafts are fetched a moment after everything else.
  const drafts = page.waitForResponse((response) => response.url().endsWith('/me/drafts'))
  await page.goto('/w/acme-corp')
  await expect(
    page.getByRole('heading', { name: /^Good (morning|afternoon|evening), Ada/ }),
  ).toBeVisible()
  // Let the home finish loading, so that the first request without a session is the click.
  await drafts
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

test('workspace settings open from the palette, people first', async () => {
  await page.goto('/w/acme-corp')
  await goTo(page, 'Settings')
  await expect(page).toHaveURL(/\/settings\/w\/acme-corp\/general$/)
  await expect(page.getByRole('heading', { name: 'General', level: 1 })).toBeVisible()

  const index = page.getByRole('navigation', { name: 'Settings index' })
  await index.getByRole('link', { name: 'People and access' }).click()
  await expect(page).toHaveURL(/\/settings\/w\/acme-corp\/people$/)
  await expect(personLine('Ada Lovelace')).toContainText('Owns it, sees everything')
  await expect(personLine('Bob Marley')).toContainText('Writes, all open projects')
})

test('change the role and clearance of a member', async () => {
  await page.goto('/settings/w/acme-corp/people')
  const person = await openFound(personLine('Bob Marley'))
  // What each role means is said in plain words.
  await expect(person.getByText(/creates and edits pages/)).toBeVisible()
  await person.getByRole('radio', { name: 'Reads', exact: true }).click()
  await expect(person.getByText(/Reads, searches, comments and asks/)).toBeVisible()
  await expect(person.getByRole('status').first()).toContainText('Saved')
  await person.getByRole('radio', { name: 'Restricted' }).click()
  await expect(person.getByRole('radio', { name: 'Restricted' })).toBeChecked()
  await expect(person.getByText(/everything, except what is marked Confidential/)).toBeVisible()

  await page.reload()
  await expect(personLine('Bob Marley')).toContainText('Reads, all open projects')
  await openFound(personLine('Bob Marley'))
  await expect(person.getByRole('radio', { name: 'Restricted' })).toBeChecked()
})

test('suspend a member, then reactivate them', async () => {
  const person = await openFound(personLine('Bob Marley'))
  await person.getByRole('button', { name: 'Suspend' }).click()
  const suspend = page.getByRole('dialog', { name: 'Suspend Bob?' })
  await expect(suspend).toContainText('Their apps are disconnected')
  await suspend.getByRole('button', { name: 'Suspend' }).click()
  await expect(person).toContainText("Suspended, can't get in")

  await person.getByRole('button', { name: 'Reactivate' }).click()
  await expect(person).not.toContainText('Suspended')
})

test('invite several people at once, then withdraw an invitation', async () => {
  await page.getByRole('button', { name: 'Invite someone' }).click()
  const dialog = page.getByRole('dialog')
  // Pasted as it comes from a list: a line of its own is another address.
  await dialog.getByRole('textbox', { name: 'Email' }).evaluate((field) => {
    const data = new DataTransfer()
    data.setData('text', 'dan@example.com, eve@example.com\nbob@example.com')
    const paste = { clipboardData: data, bubbles: true, cancelable: true }
    field.dispatchEvent(new ClipboardEvent('paste', paste))
  })
  await dialog.getByRole('radio', { name: 'Read', exact: true }).click()
  await dialog.getByRole('button', { name: /^Advanced/ }).click()
  await dialog.getByRole('radio', { name: 'Public' }).click()
  const answer = dialog.getByRole('group', { name: 'What they will see' })
  await expect(answer).toContainText("They won't see Atlas")
  await dialog.getByRole('checkbox', { name: 'Atlas' }).click()
  await expect(answer).toContainText(
    'Each of them will open General, plus Atlas, and will be able to read.',
  )
  await dialog.getByRole('button', { name: 'Send the invites' }).click()

  await expect(dialog.getByRole('heading', { name: 'Invites ready' })).toBeVisible()
  await expect(dialog.getByRole('textbox', { name: /^Link for / })).toHaveCount(2)
  await expect(dialog.getByRole('textbox', { name: 'Link for dan@example.com' })).toHaveValue(
    /\/invite\//,
  )
  await dialog.getByRole('button', { name: 'Done' }).click()

  const dan = inviteLine('dan@example.com')
  await expect(dan).toContainText('Will be able to read, the open projects and 1 private one')
  await openFound(dan)
  await dan.getByRole('button', { name: 'Withdraw the invite' }).click()
  const confirm = page.getByRole('dialog', { name: 'Withdraw the invite?' })
  await expect(confirm).toContainText('The link sent to dan@example.com stops working')
  await confirm.getByRole('button', { name: 'Withdraw' }).click()
  await expect(dan).toHaveCount(0)
  await expect(inviteLine('eve@example.com')).toBeVisible()
})

test('add a confidentiality level and rename it', async () => {
  await page.goto('/settings/w/acme-corp/people?open=ws.levels')
  const line = await openLine(page, 'ws.levels')
  await line.getByRole('button', { name: 'Add a level' }).click()
  const add = page.getByRole('dialog', { name: 'Add a level' })
  await expect(add.getByText(/A level can't be removed later/)).toBeVisible()
  await add.getByRole('textbox', { name: 'What it is called' }).fill('Board only')
  // It starts after the most confidential one.
  await expect(add.getByLabel('Where it goes')).toHaveValue('40')
  await add.getByRole('button', { name: 'Add', exact: true }).click()

  const last = line.getByRole('listitem').last()
  await expect(last).toContainText('Board only')

  await line.getByRole('button', { name: 'Edit Board only' }).click()
  await line.getByRole('textbox', { name: 'Name of the level' }).fill('Board')
  await line.getByRole('button', { name: 'Save' }).click()
  await expect(last).toContainText('Board')
  await expect(last).not.toContainText('Board only')
  await expect(last).toContainText('One person reads it')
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
  const visibility = await openLine(page, 'project.visibility')
  await visibility.getByRole('radio', { name: /^Everyone in the workspace/ }).click()
  const open = page.getByRole('dialog', { name: 'Open “Atlas” to everyone?' })
  await expect(open).toContainText('1 more person will be able to get in')
  await expect(open).toContainText('Bob Marley')
  await open.getByRole('button', { name: 'Open to everyone' }).click()
  await expect(open).toBeHidden()
  await expect(visibility).toContainText('Everyone in Acme Corp')

  const start = await openLine(page, 'project.startLevel')
  await start.getByRole('radio', { name: /^Internal/ }).click()
  await expect(start.getByRole('status').first()).toContainText('Saved')
  await page.goto('/settings/w/acme-corp/p/atlas?open=project.facts')
  const facts = await openLine(page, 'project.facts')
  await facts.getByRole('radio', { name: /^Someone checks it first/ }).click()
  await expect(facts.getByRole('status').first()).toContainText('Saved')

  await openLine(page, 'project.visibility')
  await visibility.getByRole('radio', { name: /^Only who you add/ }).click()
  const close = page.getByRole('dialog', { name: 'Make “Atlas” private?' })
  await expect(close).toContainText('1 person will no longer be able to open it')
  await close.getByRole('button', { name: 'Make it private' }).click()
  await expect(close).toBeHidden()
  // The line folds itself once saved: opening another one waits for it, or the page moves.
  await expect(visibility.getByRole('button', { expanded: true })).toHaveCount(0)
  await expect(visibility).toContainText('Only')

  const people = await openLine(page, 'project.people')
  await people.getByRole('button', { name: 'Add someone' }).click()
  await people.getByLabel('Who do you add?').selectOption({ label: 'Bob Marley' })
  await people.getByLabel('What they can do here').selectOption({ label: 'Writes' })
  await people.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(people.getByLabel('What Bob Marley can do here')).toHaveValue('editor')
})

test('the page of people answers both questions', async () => {
  // What a person opens, and how far they read.
  await page.goto('/settings/w/acme-corp/people')
  const person = await openFound(personLine('Bob Marley'))
  await expect(person).toContainText('Reads, the open projects and 1 private one')
  await expect(person.getByRole('checkbox', { name: 'Atlas' })).toBeChecked()
  await expect(person.getByText('In Atlas, instead, they write.')).toBeVisible()
  await expect(
    person.getByText(
      /Inside those projects they read everything, except what is marked Confidential.*Board/,
    ),
  ).toBeVisible()

  // Who opens a project: the address of the page that said it leads there.
  await page.goto('/settings/w/acme-corp/access')
  const atlas = page.locator('[data-line^="project:"]').filter({ hasText: 'Atlas' })
  await expect(atlas).toContainText('Private, 2 people open it')
  await openFound(atlas)
  const bob = atlas.getByRole('listitem').filter({ hasText: 'Bob Marley' })
  await expect(bob).toContainText('Here, instead, they write')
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
  await expect(page.getByText('Nothing like that happened.')).toBeVisible()
})

test('model settings: the test button explains an unconfigured provider', async () => {
  await page.goto('/settings/w/acme-corp/models?open=ws.modelAnswers')
  const line = await openLine(page, 'ws.modelAnswers')
  await line.getByRole('button', { name: 'Use a model of your own' }).click()
  const form = page.getByRole('dialog', { name: 'Model for answers' })
  const address = form.getByRole('textbox', { name: 'Address' })
  await form.getByLabel('Provider').selectOption({ label: 'Compatible with OpenAI' })
  await form.getByRole('textbox', { name: 'Model' }).fill('test-model')
  await address.fill('127.0.0.1:9/v1')
  await form.getByRole('button', { name: 'Save' }).click()
  await expect(form.getByText('The address has to start with https:// or http://.')).toBeVisible()

  // A private address the instance does not allow is refused by the server.
  await address.fill('https://10.0.0.1/v1')
  await form.getByRole('button', { name: 'Save' }).click()
  await expect(form.getByText(/Syna can't connect to this address/)).toBeVisible()

  // The e2e stack allows 127.0.0.1, where nothing answers.
  await address.fill('http://127.0.0.1:9/v1')
  await form.getByRole('button', { name: 'Save' }).click()
  await expect(form).toBeHidden()
  await expect(line).toContainText('Your own: test-model')

  // No key for this address: the test says so in plain words.
  await line.getByRole('button', { name: 'Test', exact: true }).click()
  await expect(line.getByRole('alert')).toContainText('This model has no API key')

  await line.getByRole('button', { name: 'Edit', exact: true }).click()
  await form.getByLabel('Key', { exact: true }).fill('sk-not-a-real-key')
  await form.getByRole('button', { name: 'Save' }).click()
  await expect(form).toBeHidden()
  await expect(line).not.toContainText('the key is missing')
  await line.getByRole('button', { name: 'Test', exact: true }).click()
  await expect(line.getByRole('alert')).toContainText("Syna can't reach the provider", {
    timeout: 20_000,
  })

  await line.getByRole('button', { name: "Back to the server's" }).click()
  await expect(line).not.toContainText('Your own: test-model')
})

test('rename the workspace', async () => {
  await page.goto('/settings/w/acme-corp/general')
  const line = await openLine(page, 'ws.name')
  await line.getByRole('textbox', { name: 'Name' }).fill('Acme Corporation')
  await line.getByRole('button', { name: 'Save' }).click()
  await expect(
    page.getByRole('navigation', { name: 'Settings index' }).getByRole('button', {
      name: /^Acme Corporation/,
    }),
  ).toBeVisible()
})

test('instance admin: deactivate and reactivate an account', async () => {
  await page.goto('/w/acme-corp')
  await goTo(page, 'Instance admin')
  await expect(page).toHaveURL(/\/settings\/server\/users$/)
  await expect(page.getByRole('heading', { name: 'Accounts and sign-in', level: 1 })).toBeVisible()

  const bob = await openAccount(page, 'Bob Marley')
  // Running the server opens no workspace: it is said before giving it.
  await bob.getByRole('button', { name: 'Let them run the server' }).click()
  const grant = page.getByRole('dialog', { name: 'Let Bob Marley run the server?' })
  await expect(grant).toContainText("They don't see what is inside workspaces they are not in")
  await grant.getByRole('button', { name: 'Keep it as is' }).click()

  await bob.getByRole('button', { name: 'Block access' }).click()
  const block = page.getByRole('dialog', { name: "Block Bob Marley's access?" })
  await expect(block).toContainText('Their apps are disconnected')
  await block.getByRole('button', { name: 'Block', exact: true }).click()
  await expect(bob).toContainText("Blocked, can't sign in")

  await bob.getByRole('button', { name: 'Unblock' }).click()
  await expect(bob).toContainText('bob@example.com')
  await expect(bob).not.toContainText("Blocked, can't sign in")
})

test('instance status says what needs attention', async () => {
  await page
    .getByRole('navigation', { name: 'Settings index' })
    .getByRole('link', {
      name: 'Status and usage',
    })
    .click()
  await expect(page.getByRole('heading', { name: 'Status and usage', level: 1 })).toBeVisible()
  // The end-to-end stack runs one worker, for uploads and imports.
  const worker = settingLine(page, 'server.worker')
  await expect(worker).toContainText('Running, last signal')
  await expect(settingLine(page, 'server.database')).toContainText('Up to date')
})
