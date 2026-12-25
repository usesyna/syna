import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, signInAdmin, signedIn, watchConsole } from './support'
import type { Person } from './support'

// Calls with the service the company already uses: the admin sets it up, a person starts
// one, everyone in the conversation joins it in a new tab. Screenshots are written only
// when SYNA_E2E_SHOTS names a folder.
const SHOTS = process.env.SYNA_E2E_SHOTS

const grace: Person = {
  name: 'Grace Hopper',
  email: 'grace@calls.example',
  password: 'cobol-1959-flowmatic',
}
const katherine: Person = {
  name: 'Katherine Johnson',
  email: 'katherine@calls.example',
  password: 'orbit-1962-friendship',
}

test.describe.configure({ mode: 'serial' })

let workspaceId: string
let slug: string
let channelId: string
let adaContext: BrowserContext
let graceContext: BrowserContext
let katherineContext: BrowserContext
let adaPage: Page
let gracePage: Page
let katherinePage: Page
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
    await adaContext.request.post('/api/v1/workspaces', { data: { name: 'Orbit Desk' } })
  ).json()
  workspaceId = workspace.id
  slug = workspace.slug
  const project = await (
    await adaContext.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
      data: { name: 'Mercury', visibility: 'workspace', default_level_rank: 10 },
    })
  ).json()
  const channel = await (
    await adaContext.request.post(`/api/v1/projects/${project.id}/channels`, {
      data: { name: 'trajectory' },
    })
  ).json()
  channelId = channel.id
  for (const person of [grace, katherine]) {
    await addMember(adaContext.request, browser, workspaceId, person)
  }
  graceContext = await signedIn(browser, grace)
  katherineContext = await signedIn(browser, katherine)
  for (const context of [graceContext, katherineContext]) {
    expect((await context.request.post(`/api/v1/conversations/${channelId}/join`)).ok()).toBe(true)
  }
  adaPage = await adaContext.newPage()
  gracePage = await graceContext.newPage()
  katherinePage = await katherineContext.newPage()
  consoleLines = [
    ...watchConsole(adaPage),
    ...watchConsole(gracePage),
    ...watchConsole(katherinePage),
  ]
})

test.afterAll(async () => {
  await adaContext?.close()
  await graceContext?.close()
  await katherineContext?.close()
})

test('calls are off until an admin turns them on with a link template', async () => {
  await open(gracePage, `/w/${slug}/c/${channelId}`)
  await expect(gracePage.getByRole('button', { name: /Start a call/ })).toHaveCount(0)

  await adaPage.goto(`/settings/w/${slug}/calls`)
  await expect(adaPage.getByRole('heading', { name: 'Chat and calls', level: 1 })).toBeVisible()
  await adaPage.locator('[data-line="ws.calls"]').getByRole('button').click()
  // Rooms need an address: choosing them leads to its line.
  await adaPage.getByRole('radio', { name: /^A new room opens/ }).click()
  const rooms = adaPage.locator('[data-line="ws.callRooms"]')
  const template = rooms.getByRole('textbox', { name: 'Address of the rooms' })
  // A template without a room is refused before it is sent.
  await template.fill('https://meet.example.com/team')
  await rooms.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(adaPage.getByText('Put {room} once, in the path or after the ?')).toBeVisible()
  await template.fill('https://meet.example.com/team/{room}')
  await expect(
    adaPage.getByText(/everyone's audio and video go to meet\.example\.com/),
  ).toBeVisible()
  await shot(adaPage, 'calls-settings-rooms')
  await rooms.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(rooms.getByRole('status')).toContainText('Saved')
  await expect(adaPage.locator('[data-line="ws.calls"]')).toContainText('A new room opens')
})

test('a writer starts a call and another member joins it in a new tab', async () => {
  await open(gracePage, `/w/${slug}/c/${channelId}`)
  await open(katherinePage, `/w/${slug}/c/${channelId}`)
  await gracePage.getByRole('button', { name: 'Start a call on meet.example.com' }).click()
  await expect(gracePage.getByText('Grace Hopper started a call')).toBeVisible()

  const card = katherinePage.getByText('Grace Hopper started a call')
  await expect(card).toBeVisible()
  const join = katherinePage.getByRole('link', { name: /Join the call on meet\.example\.com/ })
  await expect(join).toHaveAttribute(
    'href',
    /^https:\/\/meet\.example\.com\/team\/syna-[a-z2-7]{26}$/,
  )
  await expect(join).toHaveAttribute('target', '_blank')
  await expect(join).toHaveAttribute('rel', 'noopener noreferrer')
  // The room is random: nothing of the channel goes to the call's server.
  expect(await join.getAttribute('href')).not.toContain('trajectory')
  await shot(katherinePage, 'calls-message-light')
  await katherinePage.emulateMedia({ colorScheme: 'dark' })
  await shot(katherinePage, 'calls-message-dark')
  await katherinePage.emulateMedia({ colorScheme: 'light' })
})

test("with people's own links, the first call asks for the link and then starts", async () => {
  const changed = await adaContext.request.patch(`/api/v1/workspaces/${workspaceId}/settings`, {
    data: { calls: 'personal', call_link_hosts: ['zoom.us'] },
  })
  expect(changed.ok()).toBe(true)
  await open(katherinePage, `/w/${slug}/c/${channelId}`)
  await katherinePage.getByRole('button', { name: 'Start a call', exact: true }).click()
  const dialog = katherinePage.getByRole('dialog', { name: 'Add your meeting link' })
  await expect(dialog).toBeVisible()
  const field = dialog.getByRole('textbox', { name: 'Your meeting link' })
  // A service the workspace does not allow is refused where the link is typed.
  await field.fill('https://meet.google.com/abc-defg-hij')
  await dialog.getByRole('button', { name: 'Save and start call' }).click()
  await expect(
    dialog.getByText("This workspace doesn't accept links from meet.google.com."),
  ).toBeVisible()
  await field.fill('https://us02web.zoom.us/j/5551234')
  await shot(katherinePage, 'calls-link-dialog')
  await dialog.getByRole('button', { name: 'Save and start call' }).click()
  await expect(dialog).toBeHidden()
  await expect(katherinePage.getByText('Katherine Johnson started a call')).toBeVisible()
  const join = gracePage.getByRole('link', { name: /Join the call on us02web\.zoom\.us/ })
  await expect(join).toHaveAttribute('href', 'https://us02web.zoom.us/j/5551234')

  // The link is kept with the account: the next call starts at once.
  await katherinePage.getByRole('button', { name: 'Start a call', exact: true }).click()
  await expect(katherinePage.getByText('Katherine Johnson started a call')).toHaveCount(2)
  await expect(dialog).toBeHidden()
})

test('a call starts in a thread, and a guest of the channel joins like everyone', async ({
  browser,
}) => {
  const changed = await adaContext.request.patch(`/api/v1/workspaces/${workspaceId}/settings`, {
    data: { calls: 'rooms', call_link_template: 'https://meet.jit.si/{room}' },
  })
  expect(changed.ok()).toBe(true)
  const root = await (
    await graceContext.request.post(`/api/v1/conversations/${channelId}/messages`, {
      data: { body: 'Can we go over the reentry numbers?' },
    })
  ).json()
  await open(gracePage, `/w/${slug}/c/${channelId}/t/${root.id}`)
  await gracePage.getByRole('button', { name: 'Start a call in this thread' }).click()
  // In the thread panel, next to the one already in the channel.
  await expect(gracePage.getByText('Grace Hopper started a call')).toHaveCount(2)
  await shot(gracePage, 'calls-thread')
  const thread = await (await graceContext.request.get(`/api/v1/messages/${root.id}/thread`)).json()
  expect(thread.replies.at(-1).call.host).toBe('meet.jit.si')

  // A guest added to the channel sees the call and its way in.
  const invited = await adaContext.request.post(`/api/v1/workspaces/${workspaceId}/guests`, {
    data: { emails: ['dorothy@partner.example'], conversation_ids: [channelId] },
  })
  expect(invited.ok()).toBe(true)
  const token = (await invited.json()).invites[0].token as string
  const guestContext = await browser.newContext()
  const accepted = await guestContext.request.post(`/api/v1/auth/invites/${token}/accept`, {
    data: { name: 'Dorothy Vaughan', password: 'fortran-1961-langley' },
  })
  expect(accepted.ok()).toBe(true)
  const guestPage = await guestContext.newPage()
  const guestConsole = watchConsole(guestPage)
  await open(guestPage, `/w/${slug}/c/${channelId}`)
  await expect(
    guestPage.getByRole('link', { name: /Join the call on meet\.example\.com/ }),
  ).toBeVisible()
  await expect(guestPage.getByRole('button', { name: 'Start a call on meet.jit.si' })).toBeVisible()
  await shot(guestPage, 'calls-guest')
  expect(guestConsole).toEqual([])
  await guestContext.close()
})

test('a call in a direct conversation reaches the other person', async () => {
  const katherineId = (await (await katherineContext.request.get('/api/v1/auth/me')).json()).user
    .id as string
  const direct = await (
    await graceContext.request.post(`/api/v1/workspaces/${workspaceId}/direct-conversations`, {
      data: { user_ids: [katherineId] },
    })
  ).json()
  await open(gracePage, `/w/${slug}/c/${direct.id}`)
  await open(katherinePage, `/w/${slug}/c/${direct.id}`)
  await gracePage.getByRole('button', { name: 'Start a call on meet.jit.si' }).click()
  const join = katherinePage.getByRole('link', { name: /Join the call on meet\.jit\.si/ })
  await expect(join).toHaveAttribute('href', /^https:\/\/meet\.jit\.si\/syna-[a-z2-7]{26}$/)
  await shot(katherinePage, 'calls-direct')
})

test('a person keeps their own link in their account', async () => {
  await gracePage.goto('/settings/you/profile?open=you.meetingLink')
  const section = gracePage.locator('[data-line="you.meetingLink"]')
  await expect(section).toBeVisible()
  await gracePage.getByRole('textbox', { name: 'Your meeting link' }).fill('http://zoom.us/j/1')
  await section.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(gracePage.getByText('Use an https link, such as https://zoom.us/j/…')).toBeVisible()
  await gracePage
    .getByRole('textbox', { name: 'Your meeting link' })
    .fill('https://grace:secret@zoom.us/my/grace.hopper')
  await section.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(gracePage.getByText('Calls you start open zoom.us.')).toBeVisible()
  // The credentials never stay with the link.
  await expect(gracePage.getByRole('textbox', { name: 'Your meeting link' })).toHaveValue(
    'https://zoom.us/my/grace.hopper',
  )
  await section.scrollIntoViewIfNeeded()
  await shot(gracePage, 'calls-account')
  await adaPage.emulateMedia({ colorScheme: 'dark' })
  await adaPage.goto(`/settings/w/${slug}/calls`)
  await expect(adaPage.getByRole('heading', { name: 'Chat and calls', level: 1 })).toBeVisible()
  await shot(adaPage, 'calls-settings-dark')
  await adaPage.emulateMedia({ colorScheme: 'light' })
})

test('the screens look right on a phone, in Italian', async () => {
  await katherinePage.setViewportSize({ width: 390, height: 844 })
  await open(katherinePage, `/w/${slug}/c/${channelId}?lang=it`)
  await expect(
    katherinePage.getByText('Katherine Johnson ha avviato una chiamata').first(),
  ).toBeVisible()
  await shot(katherinePage, 'calls-phone-it')
  await katherinePage.getByRole('button', { name: 'Altro', exact: true }).click()
  await expect(katherinePage.getByRole('menuitem', { name: 'Avvia chiamata' })).toBeVisible()
  await shot(katherinePage, 'calls-phone-menu-it')
  await katherinePage.keyboard.press('Escape')
  await adaPage.setViewportSize({ width: 390, height: 844 })
  await adaPage.goto(`/settings/w/${slug}/calls?lang=it`)
  await expect(adaPage.getByRole('heading', { name: 'Chat e chiamate', level: 1 })).toBeVisible()
  await shot(adaPage, 'calls-settings-phone-it')
  await adaPage.setViewportSize({ width: 1280, height: 800 })
  await katherinePage.setViewportSize({ width: 1280, height: 800 })
  expect(consoleLines).toEqual([])
})
