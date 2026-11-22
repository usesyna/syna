import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, signInAdmin, watchConsole } from './support'
import type { Person } from './support'

// Settings, one place grouped by who a setting applies to: the index in place of the sidebar,
// a workspace that opens like an accordion with its projects, the search of ⌘, across every
// workspace, what a member reads and whom they ask, the addresses of before, the phone list.
// Screenshots only when SYNA_E2E_SHOTS names a folder.
const SHOTS = process.env.SYNA_E2E_SHOTS
const DESKTOP = { width: 1440, height: 900 }
const PHONE = { width: 390, height: 844 }

const kate: Person = { name: 'Kate Bell', email: 'kbell@example.com', password: 'settings-lab-1' }

test.describe.configure({ mode: 'serial' })

let slug: string
let workspaceId: string
let adaContext: BrowserContext
let kateContext: BrowserContext
let adaPage: Page
let katePage: Page
let adaLines: string[] = []
let kateLines: string[] = []

async function shot(page: Page, name: string) {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png` })
}

function index(page: Page) {
  return page.getByRole('navigation', { name: 'Settings index' })
}

test.beforeAll(async ({ browser }) => {
  adaContext = await browser.newContext({ viewport: DESKTOP })
  await signInAdmin(adaContext.request)
  const workspace = await (
    await adaContext.request.post('/api/v1/workspaces', { data: { name: 'Settings Lab' } })
  ).json()
  slug = workspace.slug
  workspaceId = workspace.id
  for (const [name, visibility] of [
    ['Atlas', 'workspace'],
    ['Vault', 'private'],
    ['Beacon', 'workspace'],
  ] as const) {
    const created = await adaContext.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
      data: { name, visibility, default_level_rank: 10 },
    })
    expect(created.ok()).toBe(true)
  }
  // More workspaces than the index lists by themselves: the recent ones, then all of them.
  for (const name of ['Settings North', 'Settings South', 'Settings East', 'Settings West']) {
    const created = await adaContext.request.post('/api/v1/workspaces', { data: { name } })
    expect(created.ok()).toBe(true)
  }
  await addMember(adaContext.request, browser, workspaceId, kate, 'editor')
  kateContext = await browser.newContext({ viewport: DESKTOP })
  const login = await kateContext.request.post('/api/v1/auth/login', {
    data: { email: kate.email, password: kate.password },
  })
  expect(login.ok()).toBe(true)
  adaPage = await adaContext.newPage()
  katePage = await kateContext.newPage()
  adaLines = watchConsole(adaPage)
  kateLines = watchConsole(katePage)
})

test.afterAll(async () => {
  await adaContext?.close()
  await kateContext?.close()
})

test('the account menu has one Settings entry, which opens the settings of where you are', async () => {
  await adaPage.goto(`/w/${slug}`)
  await adaPage.getByRole('button', { name: /^Account menu:/ }).click()
  await expect(adaPage.getByRole('menuitem', { name: 'Profile' })).toHaveCount(0)
  await expect(adaPage.getByRole('menuitem', { name: 'Administration' })).toHaveCount(0)
  await expect(adaPage.getByRole('menuitem', { name: 'People', exact: true })).toHaveCount(0)
  await adaPage.getByRole('menuitem', { name: /^Settings/ }).click()
  await expect(adaPage).toHaveURL(/\/settings\/you\/profile$/)
  await expect(adaPage.getByRole('heading', { name: 'Profile', level: 1 })).toBeVisible()
  await expect(adaPage.getByText('Only for you', { exact: true })).toBeVisible()
  // The index is grouped by who a setting applies to; the server for its admins.
  for (const group of ['You', 'Workspaces', 'Server']) {
    await expect(index(adaPage).getByRole('heading', { name: group, exact: true })).toBeVisible()
  }
  await shot(adaPage, 'settings-profile-light')
  await index(adaPage).getByRole('link', { name: 'Appearance and language' }).click()
  await expect(adaPage.getByRole('radiogroup', { name: 'Theme' })).toBeVisible()
  await expect(adaPage.getByRole('radiogroup', { name: 'Language' })).toBeVisible()
  await adaPage.getByRole('link', { name: 'Back to Settings Lab' }).click()
  await expect(adaPage).toHaveURL(new RegExp(`/w/${slug}$`))
})

test('a workspace opens like an accordion, with its pages and its projects', async () => {
  await adaPage.goto(`/settings/w/${slug}/general`)
  const row = index(adaPage).getByRole('link', { name: /^Settings Lab/ })
  await expect(row).toHaveAttribute('aria-expanded', 'true')
  await expect(index(adaPage).getByRole('link', { name: 'Who sees what' })).toBeVisible()
  await expect(adaPage.getByText('Projects of Settings Lab')).toBeVisible()
  await expect(
    adaPage.getByText(/The owners and admins of Settings Lab change it, you/),
  ).toBeVisible()
  await shot(adaPage, 'settings-workspace-owner-light')

  // Another workspace opens in its place, on its general settings.
  await index(adaPage)
    .getByRole('button', { name: /^All workspaces/ })
    .click()
  await index(adaPage)
    .getByRole('searchbox', { name: /Filter the/ })
    .fill('north')
  await index(adaPage)
    .getByRole('link', { name: /^Settings North/ })
    .click()
  await expect(adaPage).toHaveURL(/\/settings\/w\/settings-north\/general$/)
  await expect(
    index(adaPage)
      .getByRole('link', { name: /^Settings North/ })
      .first(),
  ).toHaveAttribute('aria-expanded', 'true')
  await expect(row).toHaveAttribute('aria-expanded', 'false')

  // Its projects: the ones used last, then all of them with a filter.
  await adaPage.goto(`/settings/w/${slug}/general`)
  await index(adaPage)
    .getByRole('button', { name: /^All projects/ })
    .click()
  await index(adaPage)
    .getByRole('searchbox', { name: /Filter the \d+ projects/ })
    .fill('vau')
  await index(adaPage).getByRole('link', { name: 'Vault' }).click()
  await expect(adaPage).toHaveURL(new RegExp(`/settings/w/${slug}/p/vault$`))
  await expect(adaPage.getByRole('heading', { name: 'Settings of Vault', level: 1 })).toBeVisible()
  await expect(adaPage.getByText('For whoever opens Vault')).toBeVisible()
})

test('⌘, opens the settings of the project you are in, and inside Settings searches everything', async () => {
  await adaPage.goto(`/w/${slug}/p/atlas`)
  await adaPage.getByRole('heading', { name: 'Atlas', level: 1 }).waitFor()
  await adaPage.keyboard.press('ControlOrMeta+Comma')
  await expect(adaPage).toHaveURL(new RegExp(`/settings/w/${slug}/p/atlas$`))
  await expect(adaPage.getByRole('heading', { name: 'Settings of Atlas', level: 1 })).toBeVisible()

  await adaPage.keyboard.press('ControlOrMeta+Comma')
  const search = adaPage.getByRole('combobox', { name: /Search the settings/ })
  await expect(search).toBeFocused()
  await expect(adaPage.getByText('Suggested')).toBeVisible()
  await search.fill('levels')
  const results = adaPage.getByRole('listbox')
  await expect(results.getByRole('option').first()).toBeVisible()
  // The same page in every workspace, with the workspace named on each result.
  await expect(results.getByText('Settings Lab', { exact: true }).first()).toBeVisible()
  await expect(results.getByText('Settings North', { exact: true }).first()).toBeVisible()
  await expect(adaPage.getByText(/results in \d+ workspaces/)).toBeVisible()
  await shot(adaPage, 'settings-search-light')
  await adaPage.keyboard.press('Enter')
  await expect(adaPage).toHaveURL(new RegExp(`/settings/w/${slug}/levels$`))

  // / opens it too, outside a field; the search finds one setting inside a page.
  await adaPage.keyboard.press('/')
  await search.fill('theme')
  await expect(adaPage.getByRole('option', { name: /Theme/ }).first()).toBeVisible()
  await adaPage.keyboard.press('Escape')
  await expect(search).toHaveCount(0)
})

test('the server settings carry agent mode, apart from usage', async () => {
  await adaPage.goto('/settings/server/ask')
  await expect(adaPage.getByRole('heading', { name: 'Ask Syna', level: 1 })).toBeVisible()
  await expect(adaPage.getByRole('switch', { name: 'Agent mode in Ask Syna' })).toBeVisible()
  await expect(adaPage.getByText('For the whole server', { exact: false }).first()).toBeVisible()
  await adaPage.goto('/settings/server/usage')
  await expect(adaPage.getByRole('switch', { name: 'Agent mode in Ask Syna' })).toHaveCount(0)
  await adaPage.goto('/settings/server/appearance')
  await expect(adaPage.getByRole('heading', { name: 'Appearance', level: 1 })).toBeVisible()
})

test('a member reads the rules that apply to them, sees the rest locked and asks an admin', async () => {
  await katePage.goto(`/settings/w/${slug}/general`)
  await expect(katePage.getByText('You can see these settings, not change them.')).toBeVisible()
  await expect(katePage.getByText('Two-step verification', { exact: true })).toBeVisible()
  await expect(katePage.getByText('Optional', { exact: true })).toBeVisible()
  await expect(katePage.getByRole('button', { name: 'Save' })).toHaveCount(0)
  // No server group for someone who does not run it.
  await expect(index(katePage).getByRole('heading', { name: 'Server' })).toHaveCount(0)
  await expect(
    index(katePage)
      .getByRole('link', { name: /Who sees what/ })
      .getByRole('img', { name: 'Read only' }),
  ).toBeVisible()
  await shot(katePage, 'settings-workspace-editor-light')

  await katePage.goto(`/settings/w/${slug}/access`)
  await expect(
    katePage.getByText('Only the owners and admins of Settings Lab open this page.'),
  ).toBeVisible()
  await katePage.getByRole('button', { name: 'Ask Ada' }).click()
  await expect(katePage).toHaveURL(/\/messages\/[0-9a-f-]{36}$/)
  await expect(
    katePage.getByRole('banner').getByRole('button', { name: 'Only Settings Lab', exact: true }),
  ).toBeVisible()

  // A project they open but do not manage: read only.
  await katePage.goto(`/settings/w/${slug}/p/atlas`)
  await expect(katePage.getByText('You can see how Atlas is set up, not change it.')).toBeVisible()
  await expect(katePage.getByText('Everyone in Settings Lab')).toBeVisible()

  // People is the same list for everyone; inviting stays with the admins.
  await katePage.goto(`/settings/w/${slug}/people`)
  await expect(katePage.getByRole('heading', { name: 'People', level: 1 })).toBeVisible()
  await expect(katePage.getByRole('button', { name: 'Ask Ada to invite someone' })).toBeVisible()
  await expect(katePage.getByRole('button', { name: 'Invite people' })).toHaveCount(0)
})

test('the addresses of before lead to their place in Settings', async () => {
  const moves: [string, RegExp][] = [
    ['/account', /\/settings\/you\/profile$/],
    ['/account/notifications', /\/settings\/you\/notifications$/],
    ['/account/security?setup=1', /\/settings\/you\/security\?setup=1$/],
    [`/w/${slug}/settings`, new RegExp(`/settings/w/${slug}/general$`)],
    [`/w/${slug}/settings/levels`, new RegExp(`/settings/w/${slug}/levels$`)],
    [`/w/${slug}/settings/agents`, new RegExp(`/settings/you/tokens/connect\\?workspace=${slug}$`)],
    [`/w/${slug}/people`, new RegExp(`/settings/w/${slug}/people$`)],
    [`/w/${slug}/p/atlas/settings`, new RegExp(`/settings/w/${slug}/p/atlas$`)],
    [`/w/${slug}/settings/projects/atlas`, new RegExp(`/settings/w/${slug}/p/atlas$`)],
    ['/admin', /\/settings\/server\/users$/],
    ['/admin/usage', /\/settings\/server\/usage$/],
    [
      `/connect-agent?workspace=${slug}`,
      new RegExp(`/settings/you/tokens/connect\\?workspace=${slug}$`),
    ],
  ]
  for (const [from, to] of moves) {
    await adaPage.goto(from)
    await expect(adaPage, from).toHaveURL(to)
  }
})

test('dark theme', async () => {
  await adaPage.emulateMedia({ colorScheme: 'dark' })
  await adaPage.evaluate(() => localStorage.setItem('syna.theme', 'system'))
  await adaPage.goto(`/settings/w/${slug}/general`)
  await expect(adaPage.getByRole('heading', { name: 'General', level: 1 })).toBeVisible()
  await shot(adaPage, 'settings-workspace-owner-dark')
  await katePage.emulateMedia({ colorScheme: 'dark' })
  await katePage.goto(`/settings/w/${slug}/models`)
  await expect(katePage.getByText('External processing ceiling')).toBeVisible()
  await shot(katePage, 'settings-models-editor-dark')
  await adaPage.emulateMedia({ colorScheme: 'light' })
  await katePage.emulateMedia({ colorScheme: 'light' })
})

test('on a phone, the same groups as a list, one page at a time', async () => {
  await katePage.setViewportSize(PHONE)
  await katePage.goto('/settings')
  await expect(katePage.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible()
  await expect(katePage.getByRole('heading', { name: 'You', level: 2 })).toBeVisible()
  await expect(katePage.getByRole('heading', { name: 'Workspaces', level: 2 })).toBeVisible()
  await shot(katePage, 'settings-phone-list')
  await katePage.getByRole('link', { name: /^Notifications/ }).click()
  await expect(katePage).toHaveURL(/\/settings\/you\/notifications$/)
  await expect(katePage.getByRole('heading', { name: 'Notifications', level: 1 })).toBeVisible()
  await shot(katePage, 'settings-phone-page')
  await katePage.getByRole('link', { name: 'Settings', exact: true }).click()
  await expect(katePage).toHaveURL(/\/settings$/)
  await katePage.getByRole('button', { name: 'Search settings' }).click()
  await katePage.getByRole('combobox', { name: /Search the settings/ }).fill('calls')
  await expect(katePage.getByRole('option').first()).toBeVisible()
  // Past the opening animation, for the picture.
  await katePage.waitForTimeout(400)
  await shot(katePage, 'settings-phone-search')
  await katePage.setViewportSize(DESKTOP)

  // An instance admin finds Server in the same list.
  await adaPage.setViewportSize(PHONE)
  await adaPage.goto('/settings')
  await expect(adaPage.getByRole('heading', { name: 'Server', level: 2 })).toBeVisible()
  await expect(adaPage.getByRole('link', { name: 'Back to Settings Lab' })).toBeVisible()
  await shot(adaPage, 'settings-phone-owner-list')
  await adaPage.emulateMedia({ colorScheme: 'dark' })
  await adaPage.goto(`/settings/w/${slug}/levels`)
  await expect(adaPage.getByRole('link', { name: 'Settings', exact: true })).toBeVisible()
  await shot(adaPage, 'settings-phone-owner-dark')
  await adaPage.emulateMedia({ colorScheme: 'light' })
  await adaPage.setViewportSize(DESKTOP)
})

test('nothing unexpected reached the console', async () => {
  expect([...adaLines, ...kateLines]).toEqual([])
})
