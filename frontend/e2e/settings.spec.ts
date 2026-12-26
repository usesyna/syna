import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, openLine, settingLine, signInAdmin, watchConsole } from './support'
import type { Person } from './support'

// Settings, one place grouped by who a setting applies to: the index in place of the sidebar,
// the workspace on screen and how to change it, the search of ⌘, whose results are the lines
// themselves, what a member reads and whom they ask, the addresses of before, the phone list.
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

function searchField(page: Page) {
  return page.getByRole('searchbox', { name: 'Search settings' })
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
  await expect(
    adaPage.getByRole('heading', { name: 'Profile and appearance', level: 1 }),
  ).toBeVisible()
  await expect(adaPage.getByText('Only for you, in all your workspaces.')).toBeVisible()
  // The index is grouped by who a setting applies to; the server for its admins.
  for (const group of ['You', 'Administration']) {
    await expect(index(adaPage).getByRole('heading', { name: group, exact: true })).toBeVisible()
  }
  await expect(index(adaPage).getByRole('button', { name: /^Settings Lab/ })).toBeVisible()
  await shot(adaPage, 'settings-profile-light')
  await openLine(adaPage, 'you.theme')
  await expect(adaPage.getByRole('radiogroup', { name: 'Theme' })).toBeVisible()
  // One line open at a time.
  await openLine(adaPage, 'you.language')
  await expect(adaPage.getByRole('radiogroup', { name: 'Language' })).toBeVisible()
  await expect(adaPage.getByRole('radiogroup', { name: 'Theme' })).toHaveCount(0)
  await adaPage.getByRole('link', { name: 'Back to Settings Lab' }).click()
  await expect(adaPage).toHaveURL(new RegExp(`/w/${slug}$`))
})

test('the index has the pages of one workspace, and its name changes workspace', async () => {
  await adaPage.goto(`/settings/w/${slug}/people`)
  const people = index(adaPage).getByRole('link', { name: 'People and access' })
  await expect(people).toHaveAttribute('aria-current', 'page')
  await expect(index(adaPage).getByRole('link', { name: 'AI and usage' })).toBeVisible()
  await expect(adaPage.getByText('For the 2 people of Settings Lab.')).toBeVisible()
  await shot(adaPage, 'settings-workspace-owner-light')

  // Another workspace takes its place, on the same page.
  await index(adaPage)
    .getByRole('button', { name: /^Settings Lab/ })
    .click()
  for (const name of ['Settings Lab', 'Settings South', 'Settings East', 'Settings West']) {
    await expect(adaPage.getByRole('menuitem', { name: new RegExp(`^${name}`) })).toBeVisible()
  }
  await adaPage.getByRole('menuitem', { name: /^Settings North/ }).click()
  await expect(adaPage).toHaveURL(/\/settings\/w\/settings-north\/people$/)
  await expect(people).toHaveAttribute('aria-current', 'page')
  await expect(index(adaPage).getByRole('button', { name: /^Settings North/ })).toBeVisible()
  await expect(index(adaPage).getByRole('button', { name: /^Settings Lab/ })).toHaveCount(0)

  // Its projects are found by name.
  await adaPage.goto(`/settings/w/${slug}/general`)
  await searchField(adaPage).fill('vau')
  await adaPage.getByRole('main').getByRole('link', { name: 'Vault' }).click()
  await expect(adaPage).toHaveURL(new RegExp(`/settings/w/${slug}/p/vault$`))
  await expect(adaPage.getByRole('heading', { name: 'Vault', level: 1 })).toBeVisible()
  await expect(adaPage.getByText('For whoever opens this project.')).toBeVisible()
  await expect(searchField(adaPage)).toHaveValue('')
})

test('⌘, opens the settings of the project you are in, and inside Settings searches everything', async () => {
  await adaPage.goto(`/w/${slug}/p/atlas`)
  await adaPage.getByRole('heading', { name: 'Atlas', level: 1 }).waitFor()
  await adaPage.keyboard.press('ControlOrMeta+Comma')
  await expect(adaPage).toHaveURL(new RegExp(`/settings/w/${slug}/p/atlas$`))
  await expect(adaPage.getByRole('heading', { name: 'Atlas', level: 1 })).toBeVisible()

  await adaPage.keyboard.press('ControlOrMeta+Comma')
  const search = searchField(adaPage)
  await expect(search).toBeFocused()
  await adaPage.keyboard.type('levels')
  // The results are the lines themselves, under the name of their page, and open right there.
  await expect(
    adaPage.getByRole('heading', { name: /^\d+ settings? with “levels”$/, level: 1 }),
  ).toBeVisible()
  await expect(
    adaPage.getByRole('main').getByRole('link', { name: 'People and access' }),
  ).toBeVisible()
  await shot(adaPage, 'settings-search-light')
  const levels = await openLine(adaPage, 'ws.levels')
  await expect(levels.getByRole('button', { name: 'Add a level' })).toBeVisible()
  await expect(adaPage).toHaveURL(new RegExp(`/settings/w/${slug}/p/atlas$`))

  // The name of a page leads to it, and ends the search.
  await adaPage.getByRole('main').getByRole('link', { name: 'People and access' }).click()
  await expect(adaPage).toHaveURL(new RegExp(`/settings/w/${slug}/people$`))
  await expect(search).toHaveValue('')
  await expect(adaPage.getByRole('heading', { name: 'People and access', level: 1 })).toBeVisible()

  // / opens it too, outside a field; the search finds one setting inside a page.
  await adaPage.keyboard.press('/')
  await expect(search).toBeFocused()
  await adaPage.keyboard.type('theme')
  await expect(settingLine(adaPage, 'you.theme')).toBeVisible()
  // The other workspaces are found by name.
  await search.fill('settings north')
  await expect(
    adaPage.getByRole('main').getByRole('link', { name: /^Settings North/ }),
  ).toBeVisible()
  await adaPage.keyboard.press('Escape')
  await expect(search).toHaveValue('')
  await expect(adaPage.getByRole('heading', { name: 'People and access', level: 1 })).toBeVisible()
})

test('the server settings carry agent mode, apart from usage', async () => {
  await adaPage.goto('/settings/server/agents?open=server.ask')
  await expect(adaPage.getByRole('heading', { name: 'AI and agents', level: 1 })).toBeVisible()
  await expect(
    adaPage.getByRole('radiogroup', { name: 'What Ask Syna can do' }).getByRole('radio'),
  ).toHaveCount(2)
  await expect(adaPage.getByText('For the whole server, for anyone with an account.')).toBeVisible()
  await adaPage.goto('/settings/server/status')
  await expect(settingLine(adaPage, 'server.cost')).toBeVisible()
  await expect(settingLine(adaPage, 'server.ask')).toHaveCount(0)
  await adaPage.goto('/settings/server/appearance')
  await expect(adaPage.getByRole('heading', { name: 'Appearance', level: 1 })).toBeVisible()
})

test('a member reads the rules that apply to them, sees the rest locked and asks an admin', async () => {
  await katePage.goto(`/settings/w/${slug}/general`)
  await expect(katePage.getByText('For everyone in Settings Lab. Ada decides.')).toBeVisible()
  const name = settingLine(katePage, 'ws.name')
  await expect(name).toContainText('Settings Lab')
  await expect(name).toContainText('Decided by Ada')
  await expect(name.getByRole('button')).toHaveCount(0)
  // No server group for someone who does not run it.
  await expect(index(katePage).getByRole('heading', { name: 'Administration' })).toHaveCount(0)
  await expect(
    index(katePage)
      .getByRole('link', { name: /Sharing and data/ })
      .getByRole('img', { name: 'Decided by the people who manage it' }),
  ).toBeVisible()
  await shot(katePage, 'settings-workspace-editor-light')

  await katePage.goto(`/settings/w/${slug}/sharing`)
  await expect(
    katePage.getByText('Only Ada, who manages Settings Lab, can open this page.'),
  ).toBeVisible()
  await katePage.getByRole('button', { name: 'Ask Ada' }).click()
  await expect(katePage).toHaveURL(/\/messages\/[0-9a-f-]{36}$/)
  await expect(
    katePage.getByRole('banner').getByRole('button', { name: 'Only Settings Lab', exact: true }),
  ).toBeVisible()

  // A project they open but do not manage: read only.
  await katePage.goto(`/settings/w/${slug}/p/atlas`)
  await expect(katePage.getByText('For whoever opens this project. Ada decides.')).toBeVisible()
  const visibility = settingLine(katePage, 'project.visibility')
  await expect(visibility).toContainText('Open to the workspace')
  await expect(visibility.getByRole('button')).toHaveCount(0)

  // People is the same list for everyone; inviting stays with the admins.
  await katePage.goto(`/settings/w/${slug}/people?open=ws.requireTwoStep`)
  await expect(katePage.getByRole('heading', { name: 'People and access', level: 1 })).toBeVisible()
  await expect(katePage.getByRole('main').getByText('Ada Lovelace').first()).toBeVisible()
  await expect(katePage.getByRole('button', { name: 'Ask Ada' })).toBeVisible()
  await expect(katePage.getByRole('button', { name: 'Invite someone' })).toHaveCount(0)
  // The rule on the code from the phone is read, not changed.
  const twoStep = settingLine(katePage, 'ws.requireTwoStep')
  await expect(twoStep).toContainText('Code from the phone for everyone')
  await expect(twoStep).toContainText('Optional')
  await expect(twoStep.getByRole('switch')).toHaveCount(0)
  await expect(twoStep.getByRole('button')).toHaveCount(0)
})

test('the addresses of before lead to their place in Settings', async () => {
  // Where each leads, and the line it opens when the page it was is a line now.
  const moves: [string, RegExp, string?][] = [
    ['/account', /\/settings\/you\/profile$/],
    ['/account/notifications', /\/settings\/you\/notifications$/],
    ['/account/security?setup=1', /\/settings\/you\/security\?setup=1$/],
    [`/w/${slug}/settings`, new RegExp(`/settings/w/${slug}/general$`)],
    [`/w/${slug}/settings/levels`, new RegExp(`/settings/w/${slug}/people$`), 'ws.levels'],
    [`/settings/w/${slug}/groups`, new RegExp(`/settings/w/${slug}/calls$`), 'ws.groups'],
    [`/settings/w/${slug}/access`, new RegExp(`/settings/w/${slug}/people\\?view=projects$`)],
    [`/w/${slug}/settings/agents`, new RegExp(`/settings/you/tokens/connect\\?workspace=${slug}$`)],
    [`/w/${slug}/people`, new RegExp(`/settings/w/${slug}/people$`)],
    [`/w/${slug}/p/atlas/settings`, new RegExp(`/settings/w/${slug}/p/atlas$`)],
    [`/w/${slug}/settings/projects/atlas`, new RegExp(`/settings/w/${slug}/p/atlas$`)],
    ['/admin', /\/settings\/server\/users$/],
    ['/admin/usage', /\/settings\/server\/status$/, 'server.cost'],
    [
      `/connect-agent?workspace=${slug}`,
      new RegExp(`/settings/you/tokens/connect\\?workspace=${slug}$`),
    ],
  ]
  for (const [from, to, line] of moves) {
    await adaPage.goto(from)
    await expect(adaPage, from).toHaveURL(to)
    if (line)
      await expect(
        settingLine(adaPage, line).locator('button[aria-expanded]').first(),
      ).toHaveAttribute('aria-expanded', 'true')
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
  await expect(settingLine(katePage, 'ws.aiLimit')).toContainText('What AI can read')
  await shot(katePage, 'settings-models-editor-dark')
  await adaPage.emulateMedia({ colorScheme: 'light' })
  await katePage.emulateMedia({ colorScheme: 'light' })
})

test('on a phone, the same groups as a list, one page at a time', async () => {
  await katePage.setViewportSize(PHONE)
  await katePage.goto('/settings')
  await expect(katePage.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible()
  await expect(index(katePage).getByRole('heading', { name: 'You', exact: true })).toBeVisible()
  await expect(index(katePage).getByRole('button', { name: /^Settings Lab/ })).toBeVisible()
  await expect(index(katePage).getByRole('heading', { name: 'Administration' })).toHaveCount(0)
  await shot(katePage, 'settings-phone-list')
  await index(katePage)
    .getByRole('link', { name: /^Notifications/ })
    .click()
  await expect(katePage).toHaveURL(/\/settings\/you\/notifications$/)
  await expect(katePage.getByRole('heading', { name: 'Notifications', level: 1 })).toBeVisible()
  await shot(katePage, 'settings-phone-page')
  await katePage.getByRole('link', { name: 'Back to the index' }).click()
  await expect(katePage).toHaveURL(/\/settings$/)
  // Typed a letter at a time: the results come under the field, which keeps the cursor.
  await searchField(katePage).click()
  await katePage.keyboard.type('calls', { delay: 60 })
  await expect(searchField(katePage)).toHaveValue('calls')
  await expect(settingLine(katePage, 'ws.calls')).toBeVisible()
  // Past the opening animation, for the picture.
  await katePage.waitForTimeout(400)
  await shot(katePage, 'settings-phone-search')
  await katePage.setViewportSize(DESKTOP)

  // An instance admin finds the server in the same list.
  await adaPage.setViewportSize(PHONE)
  await adaPage.goto('/settings')
  await expect(index(adaPage).getByRole('heading', { name: 'Administration' })).toBeVisible()
  await expect(adaPage.getByRole('link', { name: 'Back to Settings Lab' })).toBeVisible()
  await shot(adaPage, 'settings-phone-owner-list')
  await adaPage.emulateMedia({ colorScheme: 'dark' })
  await adaPage.goto(`/settings/w/${slug}/people?open=ws.levels`)
  await expect(adaPage.getByRole('link', { name: 'Back to the index' })).toBeVisible()
  await shot(adaPage, 'settings-phone-owner-dark')
  await adaPage.emulateMedia({ colorScheme: 'light' })
  await adaPage.setViewportSize(DESKTOP)
})

test('nothing unexpected reached the console', async () => {
  expect([...adaLines, ...kateLines]).toEqual([])
})
