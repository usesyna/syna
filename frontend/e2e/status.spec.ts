import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, signInAdmin, signedIn, watchConsole } from './support'
import type { Person } from './support'

// A person's status, away and paused notifications, from the user menu at the bottom of the
// sidebar, as another person sees them live. Screenshots only when SYNA_E2E_SHOTS names a folder.
const SHOTS = process.env.SYNA_E2E_SHOTS
const DESKTOP = { width: 1440, height: 900 }

const kate: Person = {
  name: 'Katherine Johnson',
  email: 'kjohnson@example.com',
  password: 'orbital-1962',
}

test.describe.configure({ mode: 'serial' })

let slug: string
let channelId: string
let directId: string
let adaContext: BrowserContext
let kateContext: BrowserContext
let adaPage: Page
let katePage: Page
let consoleLines: string[] = []

/** Opens a page and waits for its live connection, so that nothing that happens next is missed. */
async function open(page: Page, path: string) {
  const socket = page.waitForEvent('websocket')
  await page.goto(path)
  await socket
  await page.waitForTimeout(400)
}

async function shot(page: Page, name: string) {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png` })
}

function accountMenu(page: Page) {
  return page.getByRole('button', { name: /^Account menu:/ })
}

/** Ada's message in the channel, as Kate sees it. */
function adaInChannel(page: Page) {
  return page.getByRole('article').filter({ hasText: 'The launch plan is in the doc' })
}

test.beforeAll(async ({ browser }) => {
  adaContext = await browser.newContext({ viewport: DESKTOP })
  await signInAdmin(adaContext.request)
  const workspace = await (
    await adaContext.request.post('/api/v1/workspaces', { data: { name: 'Status Lab' } })
  ).json()
  slug = workspace.slug
  const project = await (
    await adaContext.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Orbit', visibility: 'workspace', default_level_rank: 10 },
    })
  ).json()
  const channel = await (
    await adaContext.request.post(`/api/v1/projects/${project.id}/channels`, {
      data: { name: 'launch' },
    })
  ).json()
  channelId = channel.id
  await addMember(adaContext.request, browser, workspace.id, kate)
  kateContext = await signedIn(browser, kate)
  const kateId = (await (await kateContext.request.get('/api/v1/auth/me')).json()).user.id
  expect((await kateContext.request.post(`/api/v1/conversations/${channelId}/join`)).ok()).toBe(
    true,
  )
  await adaContext.request.post(`/api/v1/conversations/${channelId}/messages`, {
    data: { body: 'The launch plan is in the doc' },
  })
  const direct = await (
    await adaContext.request.post(`/api/v1/workspaces/${workspace.id}/direct-conversations`, {
      data: { user_ids: [kateId] },
    })
  ).json()
  directId = direct.id
  await adaContext.request.post(`/api/v1/conversations/${directId}/messages`, {
    data: { body: 'Ping me when you are free' },
  })
  adaPage = await adaContext.newPage()
  katePage = await kateContext.newPage()
  await katePage.setViewportSize(DESKTOP)
  consoleLines = [...watchConsole(adaPage), ...watchConsole(katePage)]
})

test.afterAll(async () => {
  await adaContext?.close()
  await kateContext?.close()
})

test('a status set from a suggestion shows next to the name for others, live', async () => {
  await open(adaPage, `/w/${slug}/c/${channelId}`)
  await open(katePage, `/w/${slug}/c/${channelId}`)
  await expect(adaInChannel(katePage)).toBeVisible()

  await accountMenu(adaPage).click()
  await expect(adaPage.getByRole('menu')).toContainText('Active')
  await shot(adaPage, 'menu-light')
  await adaPage.getByRole('menuitem', { name: 'Update your status' }).click()
  const dialog = adaPage.getByRole('dialog', { name: 'Set a status' })
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: /In a meeting/ }).click()
  await expect(dialog.getByRole('textbox', { name: 'Status' })).toHaveValue('In a meeting')
  await expect(dialog.getByRole('combobox', { name: 'Clear after' })).toHaveValue('1h')
  await shot(adaPage, 'status-dialog')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog).toBeHidden()

  // Ada's own row and Kate's view of Ada's message, without reloading.
  await expect(accountMenu(adaPage)).toHaveAccessibleName(/In a meeting/)
  await expect(
    adaInChannel(katePage).getByRole('img', { name: /^In a meeting · until/ }),
  ).toBeVisible()
  await expect(
    katePage
      .getByRole('link', { name: /^Ada Lovelace/ })
      .getByRole('img', { name: /In a meeting/ }),
  ).toBeVisible()
  await shot(katePage, 'author-with-status')

  // In the direct conversation: the header says it too.
  await open(katePage, `/w/${slug}/c/${directId}`)
  await expect(katePage.getByRole('img', { name: /^In a meeting · until/ }).first()).toBeVisible()
  await expect(katePage.getByText('In a meeting', { exact: true }).first()).toBeVisible()

  // Cleared: gone for Kate too.
  await accountMenu(adaPage).click()
  await adaPage.getByRole('menuitem', { name: 'Clear status' }).click()
  await expect(katePage.getByRole('img', { name: /In a meeting/ })).toHaveCount(0)
})

test('away by hand changes the dot others see', async () => {
  const header = katePage.locator('header')
  await expect(header.getByText('Online', { exact: true })).toBeVisible()
  await accountMenu(adaPage).click()
  await adaPage.getByRole('menuitem', { name: 'Set yourself as away' }).click()
  await expect(header.getByText('Away', { exact: true })).toBeVisible()
  await expect(accountMenu(adaPage)).toHaveAccessibleName(/Away/)

  await accountMenu(adaPage).click()
  await adaPage.getByRole('menuitem', { name: 'Set yourself as active' }).click()
  await expect(header.getByText('Online', { exact: true })).toBeVisible()
})

test('pausing notifications shows a quiet mark and a hint in the direct conversation', async () => {
  await accountMenu(adaPage).click()
  await adaPage.getByRole('menuitem', { name: 'Pause notifications' }).click()
  await adaPage.getByRole('menuitem', { name: 'For 1 hour' }).click()

  await expect(katePage.getByText('Ada Lovelace has paused notifications.')).toBeVisible()
  await expect(katePage.locator('header').getByText(/Paused until/)).toBeVisible()
  await expect(katePage.locator('[data-paused]').first()).toBeVisible()
  await shot(katePage, 'direct-paused')

  await accountMenu(adaPage).click()
  // A time of day, said with the day when the pause runs past midnight.
  await expect(adaPage.getByRole('menu')).toContainText(/Paused until (tomorrow at )?\d{1,2}:\d{2}/)
  await adaPage.getByRole('menuitem', { name: /^Notifications paused/ }).click()
  await adaPage.getByRole('menuitem', { name: 'Resume notifications' }).click()
  await expect(katePage.getByText('Ada Lovelace has paused notifications.')).toBeHidden()
})

test('the menu reaches profile, settings and administration', async () => {
  for (const [item, url] of [
    ['Profile', /\/account$/],
    ['Settings', new RegExp(`/w/${slug}/settings`)],
    ['Administration', /\/admin/],
  ] as const) {
    await accountMenu(adaPage).click()
    await adaPage.getByRole('menuitem', { name: item, exact: true }).click()
    await expect(adaPage).toHaveURL(url)
  }
  // Kate looks after nothing: no administration and no settings, but what concerns every
  // member by name, the people of the workspace and connecting an agent.
  await katePage.goto(`/w/${slug}`)
  await accountMenu(katePage).click()
  await expect(katePage.getByRole('menuitem', { name: 'Profile' })).toBeVisible()
  await expect(katePage.getByRole('menuitem', { name: 'Administration' })).toHaveCount(0)
  await expect(katePage.getByRole('menuitem', { name: 'Settings', exact: true })).toHaveCount(0)
  await katePage.getByRole('menuitem', { name: 'People', exact: true }).click()
  await expect(katePage).toHaveURL(new RegExp(`/w/${slug}/people`))
  await expect(katePage.getByRole('main').getByRole('navigation')).toHaveCount(0)
  await accountMenu(katePage).click()
  await katePage.getByRole('menuitem', { name: 'Connect an agent' }).click()
  await expect(katePage).toHaveURL(new RegExp(`/w/${slug}/settings/agents`))
  await expect(katePage.getByRole('heading', { name: 'Connect an agent', level: 1 })).toBeVisible()
})

test('on a phone the menu opens as a sheet, and signs out', async ({ browser }) => {
  const phone = await browser.newContext({ viewport: { width: 390, height: 844 } })
  await phone.request.post('/api/v1/auth/login', {
    data: { email: kate.email, password: kate.password },
  })
  const small = await phone.newPage()
  await small.goto(`/w/${slug}`)
  const drawer = small.getByRole('dialog', { name: 'Workspace' })
  await small.getByRole('button', { name: 'Open navigation' }).click()
  await accountMenu(small).click()
  const sheet = small.getByRole('dialog', { name: 'Your account' })
  await expect(sheet).toBeVisible()
  // The sheet takes the screen: the drawer is gone behind it, and closing it returns to the page.
  await expect(drawer).toBeHidden()
  await expect(sheet.getByRole('button', { name: 'Update your status' })).toBeVisible()
  await shot(small, 'menu-phone')
  await small.keyboard.press('Escape')
  await expect(sheet).toBeHidden()
  await expect(drawer).toBeHidden()

  // Its dialogs open from the sheet too.
  await small.getByRole('button', { name: 'Open navigation' }).click()
  await accountMenu(small).click()
  await sheet.getByRole('button', { name: 'Update your status' }).click()
  const status = small.getByRole('dialog', { name: 'Set a status' })
  await expect(status).toBeVisible()
  await small.keyboard.press('Escape')
  await expect(status).toBeHidden()

  await small.getByRole('button', { name: 'Open navigation' }).click()
  await accountMenu(small).click()
  const overflow = await small.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  await sheet.getByRole('button', { name: 'Sign out' }).click()
  await expect(small).toHaveURL(/\/login$/)
  await phone.close()
})

test('sign out works from the menu', async () => {
  await accountMenu(adaPage).click()
  await adaPage.getByRole('menuitem', { name: 'Sign out' }).click()
  await expect(adaPage).toHaveURL(/\/login$/)
  expect(consoleLines).toEqual([])
})
