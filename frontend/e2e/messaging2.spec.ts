import { expect, request, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, signInAdmin, signedIn, watchConsole } from './support'
import type { Person } from './support'

// The second half of messaging: notifications, scheduled messages, bots and guests.
// Screenshots are written only when SYNA_E2E_SHOTS names a folder.
const SHOTS = process.env.SYNA_E2E_SHOTS

const ida: Person = { name: 'Ida Rhodes', email: 'rhodes@example.com', password: 'univac-1950' }

const guestPerson: Person = {
  name: 'Ana Costa',
  email: 'ana@partner.example',
  password: 'partner-pass-77',
}

test.describe.configure({ mode: 'serial' })

let workspaceId: string
let slug: string
let channelId: string
let idaId: string
let adaContext: BrowserContext
let idaContext: BrowserContext
let adaPage: Page
let idaPage: Page
let consoleLines: string[] = []

/** Opens a page and waits for its live connection, so that nothing posted next is missed. */
async function open(page: Page, path: string) {
  const socket = page.waitForEvent('websocket')
  await page.goto(path)
  await socket
  await page.waitForTimeout(400)
}

async function shot(page: Page, name: string) {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png` })
}

test.beforeAll(async ({ browser }) => {
  adaContext = await browser.newContext()
  await signInAdmin(adaContext.request)
  const workspace = await (
    await adaContext.request.post('/api/v1/workspaces', { data: { name: 'Signals Lab' } })
  ).json()
  workspaceId = workspace.id
  slug = workspace.slug
  const project = await (
    await adaContext.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
      data: { name: 'Atlas', visibility: 'workspace', default_level_rank: 10 },
    })
  ).json()
  const channel = await (
    await adaContext.request.post(`/api/v1/projects/${project.id}/channels`, {
      data: { name: 'launch' },
    })
  ).json()
  channelId = channel.id
  await addMember(adaContext.request, browser, workspaceId, ida)
  idaContext = await signedIn(browser, ida)
  idaId = (await (await idaContext.request.get('/api/v1/auth/me')).json()).user.id
  expect((await idaContext.request.post(`/api/v1/conversations/${channelId}/join`)).ok()).toBe(true)
  adaPage = await adaContext.newPage()
  idaPage = await idaContext.newPage()
  consoleLines = [...watchConsole(adaPage), ...watchConsole(idaPage)]
})

test.afterAll(async () => {
  await adaContext?.close()
  await idaContext?.close()
})

test('a mention rings the bell and the notification opens the message', async () => {
  await open(idaPage, `/w/${slug}`)
  const bell = idaPage.getByRole('button', { name: 'Notifications' })
  await expect(bell).toBeVisible()

  const response = await adaContext.request.post(`/api/v1/conversations/${channelId}/messages`, {
    data: { body: `Ida, can you review the plan? [[user:${idaId}]]` },
  })
  expect(response.ok()).toBe(true)
  const message = (await response.json()) as { id: string }

  // Live, without a reload: the count comes from the server.
  const ringing = idaPage.getByRole('button', { name: 'Notifications, 1 unread' })
  await expect(ringing).toBeVisible()
  await ringing.click()
  const centre = idaPage.getByRole('dialog', { name: 'Notifications' })
  await expect(centre).toContainText('Ada Lovelace')
  await expect(centre).toContainText('mentioned you in')
  await shot(idaPage, 'notifications-centre')

  await centre.getByRole('link', { name: /mentioned you/ }).click()
  await expect(idaPage).toHaveURL(new RegExp(`/messages/${channelId}\\?message=${message.id}$`))
  await expect(idaPage.getByRole('log').first()).toContainText('can you review the plan')
  // Read on open: the count is gone.
  await expect(idaPage.getByRole('button', { name: 'Notifications', exact: true })).toBeVisible()
})

test('mark all as read and the unread view', async () => {
  // Away from the conversation: what is posted while someone reads it is read at once.
  await open(idaPage, `/w/${slug}`)
  for (const text of ['one', 'two']) {
    await adaContext.request.post(`/api/v1/conversations/${channelId}/messages`, {
      data: { body: `${text} [[user:${idaId}]]` },
    })
  }
  await idaPage.getByRole('button', { name: /^Notifications, \d+ unread$/ }).click()
  const centre = idaPage.getByRole('dialog', { name: 'Notifications' })
  await centre.getByRole('radio', { name: 'Unread' }).click()
  await expect(centre.getByRole('link', { name: /mentioned you/ }).first()).toBeVisible()
  await centre.getByRole('button', { name: 'Mark all as read' }).click()
  await expect(idaPage.getByRole('button', { name: 'Notifications', exact: true })).toBeVisible()
})

test('notification settings: quiet hours persist, a conversation level changes, push says why not', async () => {
  await idaPage.goto('/settings/you/notifications')
  await expect(idaPage.getByRole('heading', { name: 'Quiet hours' })).toBeVisible()
  // The e2e server has no mail or push keys: the page says so instead of offering a dead switch.
  await expect(idaPage.getByText("This server doesn't send email")).toBeVisible()
  await expect(idaPage.getByText("Push isn't set up on this server")).toBeVisible()

  await idaPage.getByRole('switch', { name: 'Do not disturb every day' }).click()
  await expect(idaPage.getByLabel('From')).toHaveValue('22:00')
  await idaPage.getByLabel('From').fill('21:30')
  const save = idaPage.getByRole('button', { name: 'Save hours' })
  await save.click()
  await expect(save).toBeHidden()
  await idaPage.reload()
  await expect(idaPage.getByLabel('From')).toHaveValue('21:30')
  await idaPage.getByRole('button', { name: 'For an hour' }).click()
  await expect(idaPage.getByText(/^Paused until/)).toBeVisible()
  await idaPage.getByRole('button', { name: 'Resume now' }).click()
  await expect(idaPage.getByRole('button', { name: 'For an hour' })).toBeVisible()

  const level = idaPage.getByRole('combobox', { name: 'Notify me about launch' })
  await level.selectOption('all')
  await expect(level).toBeEnabled()
  await expect(level).toHaveValue('all')
  await idaPage.reload()
  await expect(level).toHaveValue('all')
  await level.selectOption('mentions')
  await expect(level).toHaveValue('mentions')
  await shot(idaPage, 'p3-settings')
})

test('a scheduled message is listed, can be cancelled, restored and sent now', async () => {
  await idaPage.goto(`/messages/${channelId}`)
  await idaPage.getByRole('button', { name: 'Only Signals Lab', exact: true }).click()
  const editor = idaPage
    .locator('section[aria-label] .syna-composer [contenteditable="true"]')
    .first()
  await editor.click()
  await idaPage.keyboard.type('Weekly numbers are in the sheet')
  await idaPage.getByRole('button', { name: 'Send later' }).click()
  await idaPage.getByRole('menuitem', { name: /Tomorrow morning/ }).click()
  await expect(idaPage.getByText(/^Scheduled for /)).toBeVisible()
  // The composer was emptied and nothing was posted yet.
  await expect(idaPage.getByRole('log').first()).not.toContainText('Weekly numbers')

  const sidebarLink = idaPage
    .getByRole('complementary', { name: 'Workspace' })
    .getByRole('link', { name: /Drafts & scheduled/ })
  await sidebarLink.click()
  await expect(idaPage).toHaveURL(new RegExp(`/w/${slug}/c/scheduled$`))
  const row = idaPage.getByRole('listitem').filter({ hasText: 'Weekly numbers are in the sheet' })
  await expect(row).toBeVisible()
  await shot(idaPage, 'p4-scheduled')

  await row.getByRole('button', { name: 'Delete' }).click()
  await expect(idaPage.getByText('Nothing scheduled')).toBeVisible()
  await idaPage.getByRole('button', { name: 'Undo' }).click()
  await expect(row).toBeVisible()

  await row.getByRole('button', { name: 'Send now' }).click()
  // Once sent, the text is the message's: the row only points to it.
  const opened = idaPage.getByRole('link', { name: 'Open the message' })
  await expect(opened).toBeVisible()
  await opened.click()
  await expect(idaPage.getByRole('log').first()).toContainText('Weekly numbers are in the sheet')
})

test('slash commands: the menu offers them at the start, /help answers for the person alone', async () => {
  await idaPage.goto(`/w/${slug}/c/${channelId}`)
  const editor = idaPage
    .locator('section[aria-label] .syna-composer [contenteditable="true"]')
    .first()
  await editor.click()
  await idaPage.keyboard.type('/sh')
  const option = idaPage.getByRole('option', { name: /\/shrug/ })
  await expect(option).toBeVisible()
  await shot(idaPage, 'p5-commands-menu')
  await option.click()
  await idaPage.keyboard.type('no idea')
  await idaPage.keyboard.press('Enter')
  await expect(idaPage.getByRole('log').first()).toContainText('no idea ¯\\_(ツ)_/¯')

  // A slash in the middle of a text opens nothing.
  await idaPage.keyboard.type('see a/b')
  await expect(idaPage.getByRole('listbox')).toHaveCount(0)
  await idaPage.keyboard.press('ControlOrMeta+A')
  await idaPage.keyboard.press('Backspace')

  await idaPage.keyboard.type('/help')
  await idaPage.keyboard.press('Escape')
  await idaPage.keyboard.press('Enter')
  const line = idaPage.getByRole('status').filter({ hasText: 'Only you can see this' })
  await expect(line).toContainText('The commands you can use here')
  await expect(line).toContainText('/shrug')
  await shot(idaPage, 'p5-commands-help')
  await line.getByRole('button', { name: 'Dismiss' }).click()
  await expect(line).toHaveCount(0)

  // An unknown command is not posted; the person may still send it as text.
  await editor.click()
  await idaPage.keyboard.type('/nosuchthing hello')
  await idaPage.keyboard.press('Enter')
  const problem = idaPage.getByRole('alert').filter({ hasText: 'no command called /nosuchthing' })
  await expect(problem).toBeVisible()
  await expect(idaPage.getByRole('log').first()).not.toContainText('nosuchthing')
  await problem.getByRole('button', { name: 'Send it as a message' }).click()
  await expect(idaPage.getByRole('log').first()).toContainText('/nosuchthing hello')
})

const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==',
  'base64',
)

test('an admin adds a custom emoji; it shows in messages, and a wrong file is refused first', async () => {
  await adaPage.goto(`/settings/w/${slug}/emoji`)
  await expect(adaPage.getByRole('heading', { name: 'Custom emoji', level: 1 })).toBeVisible()
  await expect(adaPage.getByText('No custom emoji yet')).toBeVisible()

  const chooser = adaPage.locator('input[type="file"]')
  await chooser.setInputFiles({
    name: 'notes.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from('hello'),
  })
  await expect(
    adaPage.getByRole('alert').filter({ hasText: 'Use a PNG, GIF or WebP image.' }),
  ).toBeVisible()

  await chooser.setInputFiles({ name: 'Party Blob.png', mimeType: 'image/png', buffer: PNG })
  await expect(adaPage.getByRole('textbox', { name: 'Name' })).toHaveValue('party-blob')
  await adaPage.getByRole('button', { name: 'Add emoji' }).click()
  await expect(adaPage.locator('li').filter({ hasText: 'Added by Ada Lovelace' })).toHaveCount(1)
  await shot(adaPage, 'p6-emoji-admin')

  // The same name twice is said before anything is sent.
  await chooser.setInputFiles({ name: 'again.png', mimeType: 'image/png', buffer: PNG })
  await adaPage.getByRole('textbox', { name: 'Name' }).fill('party-blob')
  await adaPage.getByRole('button', { name: 'Add emoji' }).click()
  await expect(adaPage.getByText('An emoji already has this name')).toBeVisible()

  await adaContext.request.post(`/api/v1/conversations/${channelId}/messages`, {
    data: { body: 'Shipped it :party-blob: and `:party-blob:` stays code' },
  })
  await idaPage.goto(`/w/${slug}/c/${channelId}`)
  await expect(
    idaPage.getByRole('log').first().getByRole('img', { name: ':party-blob:' }),
  ).toHaveCount(1)
  await shot(idaPage, 'p6-emoji-message')
})

test('a bot is added in settings, posts through its token, and offers a command', async () => {
  await adaPage.goto(`/settings/w/${slug}/bots`)
  await expect(adaPage.getByRole('heading', { name: 'Bots', level: 1 })).toBeVisible()
  await expect(adaPage.getByText('No bots yet')).toBeVisible()
  await adaPage.getByRole('button', { name: 'Add a bot' }).first().click()
  const create = adaPage.getByRole('dialog', { name: 'Add a bot' })
  // The creation says in one sentence what the bot will reach.
  await expect(create).toContainText('will read and post only in the conversations you add it to')
  await create.getByRole('textbox', { name: 'Name' }).fill('Standup bot')
  await create.getByRole('textbox', { name: /What it does/ }).fill('Collects standup notes')
  await create.getByRole('textbox', { name: /Emoji/ }).fill('🤖')
  await create.getByRole('button', { name: 'Add bot' }).click()

  // Straight on to its token, shown once.
  const dialog = adaPage.getByRole('dialog', { name: 'Standup bot' })
  await dialog.getByRole('textbox', { name: 'Token name' }).fill('e2e')
  await dialog.getByRole('button', { name: 'Create token' }).click()
  const token = await dialog.getByRole('textbox', { name: /Token of e2e/ }).inputValue()
  expect(token.length).toBeGreaterThan(20)
  await expect(dialog).toContainText('shown only once')
  await dialog.getByRole('button', { name: 'I have copied it' }).click()
  await expect(dialog.getByRole('textbox', { name: /Token of e2e/ })).toHaveCount(0)
  await shot(adaPage, 'p7-bot-token')

  await dialog.getByRole('tab', { name: 'Conversations' }).click()
  await dialog
    .getByRole('combobox', { name: 'Add to a channel' })
    .selectOption({ label: '#launch' })
  await dialog.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(dialog.getByText('#launch')).toBeVisible()
  await dialog.getByRole('tab', { name: 'Events' }).click()
  await expect(dialog).toContainText('message.created')
  await shot(adaPage, 'p7-bot-events')
  await adaPage.keyboard.press('Escape')

  // The bot posts and registers a command with its own token.
  const bot = await request.newContext({
    baseURL: `http://localhost:${process.env.SYNA_E2E_WEB_PORT ?? 5190}`,
    extraHTTPHeaders: { Authorization: `Bearer ${token}` },
  })
  const posted = await bot.post(`/api/v1/conversations/${channelId}/messages`, {
    data: { body: 'Standup starts now. Reply here with your notes.' },
  })
  expect(posted.ok()).toBe(true)
  const registered = await bot.put('/api/v1/bots/me/commands', {
    data: [{ name: 'standup', description: 'Start the standup', argument_hint: '[team]' }],
  })
  expect(registered.ok()).toBe(true)
  await bot.dispose()

  await idaPage.goto(`/w/${slug}/c/${channelId}`)
  const message = idaPage.getByRole('article').filter({ hasText: 'Standup starts now' })
  await expect(message).toBeVisible()
  await expect(message.getByText('Bot', { exact: true })).toBeVisible()
  await expect(message.getByText('Standup bot')).toBeVisible()
  await shot(idaPage, 'p1-bot-message')

  const editor = idaPage
    .locator('section[aria-label] .syna-composer [contenteditable="true"]')
    .first()
  await editor.click()
  await idaPage.keyboard.type('/stand')
  await expect(idaPage.getByRole('option', { name: /\/standup/ })).toBeVisible()
  await idaPage.getByRole('option', { name: /\/standup/ }).click()
  await idaPage.keyboard.type('platform')
  await idaPage.keyboard.press('Enter')
  const waiting = idaPage.getByRole('status').filter({ hasText: '/standup sent to Standup bot' })
  await expect(waiting).toBeVisible()
  await expect(idaPage.getByRole('log').first()).not.toContainText('/standup platform')
  await shot(idaPage, 'p5-command-waiting')
})

test('an incoming webhook is created from the channel details and posts as an integration', async () => {
  await adaPage.goto(`/w/${slug}/c/${channelId}`)
  await adaPage.getByRole('button', { name: 'More', exact: true }).click()
  await adaPage.getByRole('menuitem', { name: 'Details' }).click()
  const details = adaPage.getByRole('dialog')
  await details.getByRole('tab', { name: 'Bots and webhooks' }).click()
  await expect(details).toContainText('Standup bot')
  await expect(details).toContainText('can only post messages in #launch')
  await details.getByRole('textbox', { name: 'Name' }).fill('Deploys')
  await details.getByRole('button', { name: 'Create webhook' }).click()
  const address = await details.getByRole('textbox', { name: 'Address of Deploys' }).inputValue()
  const secret = await details.getByRole('textbox', { name: 'Secret of Deploys' }).inputValue()
  expect(address).toContain('/hooks/channels/')
  await shot(adaPage, 'p7-webhook-created')

  const hook = await request.newContext({ extraHTTPHeaders: { Authorization: `Bearer ${secret}` } })
  const posted = await hook.post(address, {
    data: { title: 'Deploy', text: 'Version 2.4 is live' },
  })
  expect(posted.ok()).toBe(true)
  await hook.dispose()
  await idaPage.goto(`/w/${slug}/c/${channelId}`)
  const message = idaPage.getByRole('article').filter({ hasText: 'Version 2.4 is live' })
  await expect(message.getByText('Integration', { exact: true })).toBeVisible()
  await expect(message.getByText('Deploys')).toBeVisible()
  await adaPage.keyboard.press('Escape')
})

test('a guest is invited to one channel, sees only that, and is tagged', async ({ browser }) => {
  await adaPage.goto(`/w/${slug}/c/${channelId}`)
  await adaPage.getByRole('button', { name: 'More', exact: true }).click()
  await adaPage.getByRole('menuitem', { name: 'Details' }).click()
  const details = adaPage.getByRole('dialog')
  await details.getByRole('tab', { name: 'Members' }).click()
  await details.getByRole('button', { name: 'Invite a guest' }).click()
  // The invitation says what a guest reaches and counts the readers it has today.
  await expect(details).toContainText('reads and writes only in this channel')
  await expect(details).toContainText('people read it today')
  await details.getByRole('textbox', { name: 'Email addresses' }).fill(guestPerson.email)
  await details.getByRole('button', { name: 'Create invitations' }).click()
  const link = await details
    .getByRole('textbox', { name: `Link for ${guestPerson.email}` })
    .inputValue()
  await shot(adaPage, 'p8-invite-guest')
  await details.getByRole('button', { name: 'I have copied them' }).click()
  await adaPage.keyboard.press('Escape')

  const token = link.split('/invite/')[1]!
  const guestContext = await browser.newContext()
  const accepted = await guestContext.request.post(`/api/v1/auth/invites/${token}/accept`, {
    data: { name: guestPerson.name, password: guestPerson.password },
  })
  expect(accepted.ok()).toBe(true)
  const guestPage = await guestContext.newPage()
  const guestConsole = watchConsole(guestPage)
  await guestPage.goto(`/w/${slug}`)
  // The home of the workspace is for members: a guest lands on their conversations.
  await expect(guestPage).toHaveURL(new RegExp(`/w/${slug}/c`))
  const side = guestPage.getByRole('complementary', { name: 'Workspace' })
  const conversations = guestPage.getByRole('main').getByRole('list').getByRole('link')
  await expect(conversations).toHaveCount(1)
  await expect(conversations).toHaveAccessibleName(/^#launch/)
  for (const hidden of ['Memories', 'Search', 'People', 'Automations', 'Settings', 'Ask Syna']) {
    await expect(side.getByRole('link', { name: hidden, exact: true })).toHaveCount(0)
  }
  await expect(side.getByRole('heading', { name: 'Projects', exact: true })).toHaveCount(0)
  await expect(side.getByRole('link', { name: /^All projects/ })).toHaveCount(0)
  await expect(side.getByRole('button', { name: 'Add a source' })).toHaveCount(0)

  // Another area is a calm page, not an error.
  await guestPage.goto(`/w/${slug}/memories`)
  await expect(
    guestPage.getByRole('heading', { name: "This part of Syna isn't available to guests" }),
  ).toBeVisible()
  await shot(guestPage, 'p8-guest-unavailable')
  await guestPage.getByRole('link', { name: 'Go to my conversations' }).click()
  await expect(guestPage).toHaveURL(new RegExp(`/w/${slug}/c`))

  // The palette offers conversations and nothing of the workspace's areas.
  await guestPage.keyboard.press('ControlOrMeta+K')
  const palette = guestPage.getByRole('dialog')
  await expect(palette.getByRole('option', { name: /Threads/ })).toBeVisible()
  await expect(palette.getByRole('option', { name: /Memories/ })).toHaveCount(0)
  await guestPage.keyboard.press('Escape')

  // The guest writes in their channel; everyone else sees the Guest tag.
  await guestPage.goto(`/w/${slug}/c/${channelId}`)
  const editor = guestPage
    .locator('section[aria-label] .syna-composer [contenteditable="true"]')
    .first()
  await editor.click()
  await guestPage.keyboard.type('Hello from the partner side')
  await guestPage.keyboard.press('Enter')
  await shot(guestPage, 'p8-guest-channel')
  await idaPage.goto(`/w/${slug}/c/${channelId}`)
  const message = idaPage.getByRole('article').filter({ hasText: 'Hello from the partner side' })
  await expect(message.getByText('Guest', { exact: true })).toBeVisible()

  // An admin sees what making them a member would give, before confirming.
  await adaPage.goto(`/w/${slug}/c/${channelId}`)
  await adaPage.getByRole('button', { name: 'More', exact: true }).click()
  await adaPage.getByRole('menuitem', { name: 'Details' }).click()
  const members = adaPage.getByRole('dialog')
  await members.getByRole('tab', { name: 'Members' }).click()
  await members.getByRole('button', { name: 'Make a member…' }).click()
  const convert = adaPage.getByRole('dialog', { name: /Make .* a member/ })
  await expect(convert).toContainText('they would read')
  await shot(adaPage, 'p8-convert-preview')
  await convert.getByRole('button', { name: 'Cancel' }).click()
  await adaPage.keyboard.press('Escape')

  expect(guestConsole).toEqual([])
  await guestContext.close()
})

test('who may invite guests follows the workspace setting, chosen under People', async () => {
  const managed = await adaContext.request.put(
    `/api/v1/conversations/${channelId}/members/${idaId}`,
    { data: { is_manager: true } },
  )
  expect(managed.ok()).toBe(true)
  const expectInviteIn = async (page: Page, allowed: boolean) => {
    await page.goto(`/w/${slug}/c/${channelId}`)
    await page.getByRole('button', { name: 'More', exact: true }).click()
    await page.getByRole('menuitem', { name: 'Details' }).click()
    const details = page.getByRole('dialog')
    await details.getByRole('tab', { name: 'Members' }).click()
    await expect(details.getByRole('button', { name: /^Add/ })).toBeVisible()
    const invite = details.getByRole('button', { name: 'Invite a guest' })
    if (allowed) await expect(invite).toBeVisible()
    else await expect(invite).toHaveCount(0)
    await page.keyboard.press('Escape')
    await expect(details).toBeHidden()
  }
  const choose = async (name: RegExp, saved: string) => {
    await adaPage.goto(`/settings/w/${slug}/people`)
    const who = adaPage.getByRole('group', { name: 'Who may invite guests' })
    await who.getByRole('radio', { name }).click()
    // Exact: the live region also announces it, after the word for the toasts.
    await expect(adaPage.getByText(saved, { exact: true })).toBeVisible()
  }

  // By default only admins: Ida manages #launch but is not offered the invitation.
  await adaPage.goto(`/settings/w/${slug}/people`)
  await expect(adaPage.getByRole('heading', { name: 'Guests', level: 2 })).toBeVisible()
  await expect(adaPage.getByRole('radio', { name: /^Admins Only owners/ })).toBeChecked()
  await expectInviteIn(idaPage, false)
  await expectInviteIn(adaPage, true)

  await choose(/^Admins and channel managers/, 'Channel managers can invite guests too')
  await expectInviteIn(idaPage, true)

  await choose(/^Nobody/, 'Guests are switched off')
  await expectInviteIn(adaPage, false)
  await expectInviteIn(idaPage, false)

  await choose(/^Admins Only owners/, 'Only admins invite guests now')
})

test('an admin chooses what notifications show and whether links get previews', async () => {
  await adaPage.goto(`/settings/w/${slug}/general`)
  const section = adaPage.getByRole('region', { name: 'Notifications and link previews' })
  const limit = section.getByRole('group', { name: 'What e-mails and push notifications may show' })
  const previews = section.getByRole('switch', { name: 'Show previews of links' })
  await expect(previews).toBeChecked()

  // Lowering the ceiling: no text leaves by e-mail or push, and there is no default to pick.
  await limit.getByRole('radio', { name: /^Who and where/ }).click()
  await expect(adaPage.getByText('Settings saved', { exact: true }).first()).toBeVisible()
  await previews.click()
  await expect(previews).not.toBeChecked()
  await adaPage.reload()
  await expect(limit.getByRole('radio', { name: /^Who and where/ })).toBeChecked()
  await expect(
    section.getByRole('group', { name: 'What they show unless someone chooses otherwise' }),
  ).toHaveCount(0)
  await expect(previews).not.toBeChecked()
  await expect(section.getByRole('switch', { name: /bots and webhooks/ })).toHaveCount(0)

  // Back as it was, for what follows.
  await limit.getByRole('radio', { name: /^The text too/ }).click()
  await expect(
    section.getByRole('group', { name: 'What they show unless someone chooses otherwise' }),
  ).toBeVisible()
  await previews.click()
  await expect(previews).toBeChecked()
})

test('screens of the notification centre', async () => {
  test.skip(!SHOTS, 'screenshots are written only when SYNA_E2E_SHOTS is set')
  await open(idaPage, `/w/${slug}`)
  const send = (body: string) =>
    adaContext.request.post(`/api/v1/conversations/${channelId}/messages`, { data: { body } })
  await send(`The new rota is up, please check your Tuesday slot [[user:${idaId}]]`)
  await send(`Reminder: standup moves to 9:30 [[user:${idaId}]]`)
  await idaPage.setViewportSize({ width: 1440, height: 900 })
  await idaPage.getByRole('button', { name: /^Notifications, \d+ unread$/ }).click()
  await expect(idaPage.getByRole('dialog', { name: 'Notifications' })).toBeVisible()
  await expect(idaPage.getByRole('link', { name: /mentioned you/ }).first()).toBeVisible()
  await shot(idaPage, 'p2-centre-light')
  await idaPage.keyboard.press('Escape')
  await idaPage.emulateMedia({ colorScheme: 'dark' })
  await idaPage.getByRole('button', { name: /^Notifications/ }).click()
  await expect(idaPage.getByRole('link', { name: /mentioned you/ }).first()).toBeVisible()
  await shot(idaPage, 'p2-centre-dark')
  await idaPage.keyboard.press('Escape')
  await idaPage.emulateMedia({ colorScheme: 'light' })
  await idaPage.goto(`/w/${slug}?lang=it`)
  await idaPage.getByRole('button', { name: /^Notifiche/ }).click()
  await expect(idaPage.getByRole('dialog', { name: 'Notifiche' })).toBeVisible()
  await expect(idaPage.getByRole('link', { name: /ti ha menzionato/ }).first()).toBeVisible()
  await shot(idaPage, 'p2-centre-it')
  await idaPage.keyboard.press('Escape')
  await idaPage.goto(`/w/${slug}?lang=en`)
  await idaPage.setViewportSize({ width: 390, height: 844 })
  await idaPage.goto(`/w/${slug}/notifications`)
  await expect(idaPage.getByRole('heading', { name: 'Notifications', level: 1 })).toBeVisible()
  await expect(idaPage.getByRole('link', { name: /mentioned you/ }).first()).toBeVisible()
  await shot(idaPage, 'p2-centre-phone')
  await idaPage.setViewportSize({ width: 1440, height: 900 })
  await idaPage.goto('/email/unsubscribe?token=not-a-real-token')
  await expect(idaPage.getByRole('heading', { name: 'This link did not work' })).toBeVisible()
  await shot(idaPage, 'p2-unsubscribe-failed')
})

test('screens in dark, on a phone and in Italian', async () => {
  test.skip(!SHOTS, 'screenshots are written only when SYNA_E2E_SHOTS is set')
  await idaPage.setViewportSize({ width: 1440, height: 900 })
  // Send later: the menu beside the send button.
  await idaPage.goto(`/w/${slug}/c/${channelId}`)
  const editor = idaPage
    .locator('section[aria-label] .syna-composer [contenteditable="true"]')
    .first()
  await editor.click()
  await idaPage.keyboard.type('Draft for tomorrow')
  await idaPage.getByRole('button', { name: 'Send later' }).click()
  await expect(idaPage.getByRole('menuitem', { name: /Tomorrow morning/ })).toBeVisible()
  await shot(idaPage, 'p4-send-later-menu')
  await idaPage.getByRole('menuitem', { name: 'Pick a date and time…' }).click()
  await expect(idaPage.getByRole('dialog', { name: 'Send later' })).toBeVisible()
  await shot(idaPage, 'p4-send-later-dialog')
  await idaPage.keyboard.press('Escape')
  await idaPage.keyboard.press('ControlOrMeta+A')
  await idaPage.keyboard.press('Backspace')

  await idaPage.emulateMedia({ colorScheme: 'dark' })
  await shot(idaPage, 'p1-channel-dark')
  await idaPage.setViewportSize({ width: 390, height: 844 })
  await idaPage.goto(`/w/${slug}/c/${channelId}`)
  await expect(idaPage.getByRole('log').first()).toContainText('Version 2.4 is live')
  await shot(idaPage, 'p1-channel-phone-dark')
  await idaPage.emulateMedia({ colorScheme: 'light' })

  // A waiting scheduled message, on a phone.
  const when = new Date(Date.now() + 26 * 3_600_000).toISOString()
  await idaContext.request.post(`/api/v1/conversations/${channelId}/scheduled-messages`, {
    data: { body: 'Reminder: retro notes are due', send_at: when },
  })
  await idaPage.goto(`/w/${slug}/c/scheduled`)
  await expect(idaPage.getByText('Reminder: retro notes are due')).toBeVisible()
  await shot(idaPage, 'p4-scheduled-phone')

  await idaPage.setViewportSize({ width: 1280, height: 1800 })
  await idaPage.goto('/settings/you/notifications?lang=it')
  await expect(idaPage.getByRole('heading', { name: 'Ore di silenzio' })).toBeVisible()
  await shot(idaPage, 'p3-settings-it')
  await idaPage.goto('/settings/you/notifications?lang=en')

  await adaPage.setViewportSize({ width: 1440, height: 900 })
  await adaPage.emulateMedia({ colorScheme: 'dark' })
  await adaPage.goto(`/settings/w/${slug}/bots`)
  await expect(adaPage.getByText('Standup bot')).toBeVisible()
  await shot(adaPage, 'p7-bots-dark')
  await adaPage.emulateMedia({ colorScheme: 'light' })
  await adaPage.setViewportSize({ width: 390, height: 844 })
  await adaPage.goto(`/settings/w/${slug}/bots`)
  await expect(adaPage.getByText('Standup bot')).toBeVisible()
  await shot(adaPage, 'p7-bots-phone')
  await adaPage.setViewportSize({ width: 1440, height: 900 })
  await adaPage.goto(`/w/${slug}/c/${channelId}`)
  await adaPage.getByRole('button', { name: 'More', exact: true }).click()
  await adaPage.getByRole('menuitem', { name: 'Details' }).click()
  await adaPage.getByRole('dialog').getByRole('tab', { name: 'Bots and webhooks' }).click()
  await expect(adaPage.getByRole('dialog')).toContainText('Deploys')
  await shot(adaPage, 'p7-channel-integrations')
  await adaPage.keyboard.press('Escape')
  await adaPage.goto(`/w/${slug}?lang=it`)
  await adaPage.goto(`/settings/w/${slug}/emoji?lang=it`)
  await expect(
    adaPage.getByRole('heading', { name: 'Emoji personalizzate', level: 1 }),
  ).toBeVisible()
  await shot(adaPage, 'p6-emoji-admin-it')
})

test('nothing unexpected reached the browser console', () => {
  expect(consoleLines).toEqual([])
})
