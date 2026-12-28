import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import {
  ada,
  addMember,
  backend,
  createWorkspace,
  signInAdmin,
  signedIn,
  watchConsole,
} from './support'
import type { Person } from './support'

// A project's page with tabs, "All projects", and the settings that moved, told in order.
test.describe.configure({ mode: 'serial' })

const WORKSPACE = 'project-tabs'
const reader: Person = {
  name: 'Rita Reader',
  email: 'rita.tabs@example.com',
  password: 'reading-every-day',
}
const writer: Person = {
  name: 'Walter Writer',
  email: 'walter.tabs@example.com',
  password: 'writing-every-day',
}

let context: BrowserContext
let page: Page
let problems: string[]
let workspaceId: string
let launch: { id: string; slug: string }
let quiet: { id: string; slug: string }

async function project(name: string) {
  const created = await context.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
    data: { name, default_level_rank: 10, fact_review_mode: 'queue' },
  })
  expect(created.ok()).toBe(true)
  return (await created.json()) as { id: string; slug: string }
}

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext()
  page = await context.newPage()
  problems = watchConsole(page)
  await signInAdmin(context.request)
  workspaceId = (await createWorkspace(context.request, 'Project Tabs', WORKSPACE)).id
  launch = await project('Launch')
  quiet = await project('Quiet')
  // Four auto-extracted facts wait for review in Launch, none in Quiet.
  backend('seed_memory.py', launch.id)
  await addMember(context.request, browser, workspaceId, reader, 'viewer')
  await addMember(context.request, browser, workspaceId, writer, 'editor')
})

test.afterAll(async () => {
  expect(problems).toEqual([])
  await context?.close()
})

const tabs = (target: Page, name: string) => target.getByRole('navigation', { name })

test('an admin walks the tabs of a project while its header stays', async () => {
  const base = `/w/${WORKSPACE}/p/${launch.slug}`
  await page.goto(base)
  const header = page.getByRole('heading', { name: 'Launch', level: 1 })
  await expect(header).toBeVisible()
  // Marks the header: a remount while switching tabs would lose the mark.
  await header.evaluate((element) => element.setAttribute('data-kept', 'yes'))
  const bar = tabs(page, 'Sections of Launch')
  await expect(bar.getByRole('link')).toHaveText([
    'Overview',
    // Four facts wait in it: otherwise it stays under "More".
    /^Review inbox/,
    'Files',
    'Automations',
    'Sources',
  ])
  await expect(bar.getByRole('link', { name: 'Overview' })).toHaveAttribute('aria-current', 'page')

  for (const [name, path] of [
    ['Review inbox', 'review'],
    ['Memories', 'memories'],
    ['Automations', 'automations'],
    ['Sources', 'sources'],
    ['Health', 'health'],
    ['Graph', 'graph'],
  ] as const) {
    if (['Memories', 'Health', 'Graph'].includes(name)) {
      await bar.getByRole('button', { name: 'More' }).click()
      await page.getByRole('menuitem', { name }).click()
    } else {
      await bar.getByRole('link', { name: new RegExp(`^${name}`) }).click()
    }
    await expect(page).toHaveURL(new RegExp(`${base}/${path}$`))
    await expect(bar.getByRole('link', { name: new RegExp(`^${name}`) })).toHaveAttribute(
      'aria-current',
      'page',
    )
    await expect(header).toHaveAttribute('data-kept', 'yes')
  }
  // Back and forward walk the tabs too.
  await page.goBack()
  await expect(page).toHaveURL(new RegExp(`${base}/health$`))
  await page.goForward()
  await expect(page).toHaveURL(new RegExp(`${base}/graph$`))
  // Settings leads to the project in Settings, where its name is changed.
  await bar.getByRole('button', { name: 'More' }).click()
  await page.getByRole('menuitem', { name: 'Settings' }).click()
  await expect(page).toHaveURL(new RegExp(`/settings/w/${WORKSPACE}/p/${launch.slug}$`))
  await page.locator('[data-line="project.name"]').getByRole('button').click()
  await expect(page.getByRole('textbox', { name: 'Name', exact: true })).toHaveValue('Launch')
})

test("a project's review tab and count are its own, and all projects sum them up", async () => {
  await page.goto(`/w/${WORKSPACE}/p/${launch.slug}/review`)
  const launchBar = tabs(page, 'Sections of Launch')
  await expect(launchBar.getByRole('link', { name: /^Review inbox/ })).toContainText('4')
  await expect(page.getByText('Signing keys rotate every 90 days').first()).toBeVisible()

  await page.goto(`/w/${WORKSPACE}/p/${quiet.slug}/review`)
  const quietBar = tabs(page, 'Sections of Quiet')
  await expect(quietBar.getByRole('link', { name: /^Review inbox/ })).toHaveText('Review inbox')
  await expect(page.getByRole('heading', { name: "You're all caught up" })).toBeVisible()
  await expect(page.getByText('Signing keys rotate every 90 days')).toHaveCount(0)

  await page.goto(`/w/${WORKSPACE}/projects`)
  await expect(page.getByRole('heading', { name: 'All projects', level: 1 })).toBeVisible()
  const list = page.getByRole('table', { name: 'All projects' })
  const projectRow = (slug: string) =>
    list.getByRole('row').filter({ has: page.locator(`a[href="/w/${WORKSPACE}/p/${slug}"]`) })
  await expect(projectRow(launch.slug)).toContainText('4 to review')
  await expect(projectRow(quiet.slug)).not.toContainText('to review')
  await list.getByRole('button', { name: 'Only Project Tabs' }).click()
  const allBar = tabs(page, 'Sections of all projects')
  await expect(allBar.getByRole('link', { name: /^Review inbox/ })).toContainText('4')
  await allBar.getByRole('link', { name: /^Review inbox/ }).click()
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/review$`))
  await expect(page.getByText('Signing keys rotate every 90 days').first()).toBeVisible()
})

test("a rule created from a project's automations tab belongs to that project", async () => {
  await page.goto(`/w/${WORKSPACE}/p/${launch.slug}/automations`)
  await page.getByRole('banner').getByRole('link', { name: 'New rule' }).click()
  await expect(page).toHaveURL(new RegExp(`/automations/new\\?project=${launch.id}$`))
  await page.getByRole('button', { name: /^Then:/ }).click()
  const labels = page.getByRole('textbox', { name: 'Labels to choose from' })
  await labels.fill('launch')
  await labels.press('Enter')
  await page.keyboard.press('Escape')
  await page.getByRole('textbox', { name: 'Name' }).fill('Launch labels')
  await page.getByRole('button', { name: 'Create rule' }).click()
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/automations/[0-9a-f-]{36}$`))
  const ruleId = page.url().split('/').at(-1)!
  const rule = (await (await context.request.get(`/api/v1/automation-rules/${ruleId}`)).json()) as {
    project_id: string | null
    name: string
  }
  expect(rule.project_id).toBe(launch.id)

  // It is listed among the project's own rules, not in the other project.
  await page.goto(`/w/${WORKSPACE}/p/${launch.slug}/automations`)
  await expect(page.getByRole('region', { name: 'Rules of this project' })).toContainText(rule.name)
  await page.goto(`/w/${WORKSPACE}/p/${quiet.slug}/automations`)
  await expect(page.getByText(rule.name, { exact: true })).toHaveCount(0)
})

test('a project opens on the page its admins choose, and goes in the archive and back', async () => {
  const base = `/w/${WORKSPACE}/p/${quiet.slug}`
  const made = await context.request.post(`/api/v1/projects/${quiet.id}/pages`, {
    data: { title: 'Start here' },
  })
  const { id } = (await made.json()) as { id: string }
  await page.goto(`${base}/pages/${id}`)
  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitem', { name: 'Use as the project’s home' }).click()
  await page.goto(base)
  const bar = tabs(page, 'Sections of Quiet')
  await expect(bar.getByRole('link', { name: 'Home' })).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('textbox', { name: 'Title' })).toHaveValue('Start here')
  await bar.getByRole('link', { name: 'Overview' }).click()
  await expect(page).toHaveURL(new RegExp(`${base}/overview$`))
  await expect(page.getByRole('heading', { name: 'Everything here' })).toBeVisible()

  await page.getByRole('button', { name: 'Project actions' }).click()
  await page.getByRole('menuitem', { name: 'Archive project' }).click()
  await expect(page.getByText('“Quiet” is archived', { exact: true })).toBeVisible()
  const sidebar = page.getByRole('complementary', { name: 'Workspace' })
  await expect(sidebar.getByRole('link', { name: 'Launch', exact: true })).toBeVisible()
  await expect(sidebar.getByRole('link', { name: 'Quiet', exact: true })).toHaveCount(0)
  await page.goto(`/w/${WORKSPACE}/projects`)
  const list = page.getByRole('table', { name: 'All projects' })
  await expect(list.getByRole('link', { name: 'Launch' })).toBeVisible()
  await expect(list.getByRole('link', { name: 'Quiet' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Archived' }).click()
  await list.getByRole('link', { name: 'Quiet' }).click()
  await page.getByRole('button', { name: 'Project actions' }).click()
  await page.getByRole('menuitem', { name: 'Take out of the archive' }).click()
  await expect(page.getByText('“Quiet” is back among the projects', { exact: true })).toBeVisible()
})

test('the old settings addresses lead to the new places', async () => {
  await page.goto(`/w/${WORKSPACE}/settings/projects`)
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/projects$`))
  await page.goto(`/w/${WORKSPACE}/settings/projects/${launch.slug}`)
  await expect(page).toHaveURL(new RegExp(`/settings/w/${WORKSPACE}/p/${launch.slug}$`))
  await page.locator('[data-line="project.name"]').getByRole('button').click()
  await expect(page.getByRole('textbox', { name: 'Name', exact: true })).toHaveValue('Launch')
  await page.goto(`/w/${WORKSPACE}/p/${launch.slug}/settings`)
  await expect(page).toHaveURL(new RegExp(`/settings/w/${WORKSPACE}/p/${launch.slug}$`))
  await page.goto(`/connect-agent?workspace=${WORKSPACE}`)
  await expect(page).toHaveURL(new RegExp(`/settings/you/tokens/connect\\?workspace=${WORKSPACE}$`))
  // Connecting an agent is the person's own, under Agents and apps.
  const connecting = page.getByRole('dialog', { name: 'Connect an assistant' })
  await expect(connecting).toBeVisible()
  await connecting.getByRole('button', { name: 'Close' }).click()
  const index = page.getByRole('navigation', { name: 'Settings index' })
  await expect(index.getByRole('link', { name: 'Agents and apps' })).toHaveAttribute(
    'aria-current',
    'page',
  )
})

test('a reader sees only the tabs they can use, and the others answer as before', async ({
  browser,
}) => {
  const own = await signedIn(browser, reader)
  const readerPage = await own.newPage()
  await readerPage.goto(`/w/${WORKSPACE}/p/${launch.slug}`)
  await expect(tabs(readerPage, 'Sections of Launch').getByRole('link')).toHaveText([
    'Overview',
    'Files',
  ])
  await tabs(readerPage, 'Sections of Launch').getByRole('button', { name: 'More' }).click()
  await expect(readerPage.getByRole('menuitem')).toHaveText(['Memories', 'Skills', 'Graph'])
  await readerPage.keyboard.press('Escape')
  await expect(tabs(readerPage, 'Sections of all projects')).toHaveCount(0)
  await readerPage.goto(`/w/${WORKSPACE}/p/${launch.slug}/review`)
  await expect(readerPage.getByRole('heading', { name: 'Reviewing is for editors' })).toBeVisible()
  await readerPage.goto(`/w/${WORKSPACE}/p/${launch.slug}/health`)
  await expect(readerPage.getByRole('heading', { name: 'For editors and admins' })).toBeVisible()
  // Its settings are read only for a reader, saying who changes them.
  await readerPage.goto(`/w/${WORKSPACE}/p/${launch.slug}/settings`)
  await expect(readerPage).toHaveURL(new RegExp(`/settings/w/${WORKSPACE}/p/${launch.slug}$`))
  await expect(readerPage.getByText('For whoever opens this project. Ada decides.')).toBeVisible()
  const nameLine = readerPage.locator('[data-line="project.name"]')
  await expect(nameLine).toContainText('Launch')
  await expect(nameLine).toContainText('Decided by the people who manage it')
  await expect(nameLine.getByRole('button')).toHaveCount(0)
  await readerPage.goto(`/w/${WORKSPACE}/projects`)
  await readerPage.getByRole('table').getByRole('button', { name: 'Only Project Tabs' }).click()
  await expect(tabs(readerPage, 'Sections of all projects').getByRole('link')).toHaveText([
    'Overview',
    'Memories',
    'Graph',
  ])
  await expect(readerPage.getByRole('button', { name: 'New project' })).toHaveCount(0)
  await own.close()
})

test('a member opens People and Connect an agent from Settings, and reads the rest', async ({
  browser,
}) => {
  const own = await signedIn(browser, writer)
  const memberPage = await own.newPage()
  // Settings is for every member: the rules that apply to them, read only.
  await memberPage.goto(`/w/${WORKSPACE}/settings`)
  await expect(memberPage).toHaveURL(new RegExp(`/settings/w/${WORKSPACE}/general$`))
  await expect(memberPage.getByText(/^For everyone in .+\. Ada decides\./)).toBeVisible()
  const nameLine = memberPage.locator('[data-line="ws.name"]')
  await expect(nameLine).toContainText('Decided by Ada')
  await expect(nameLine.getByRole('button')).toHaveCount(0)
  await memberPage.goto(`/w/${WORKSPACE}/people`)
  await expect(memberPage).toHaveURL(new RegExp(`/settings/w/${WORKSPACE}/people$`))
  await expect(
    memberPage.getByRole('heading', { name: 'People and access', level: 1 }),
  ).toBeVisible()
  await memberPage.goto(`/w/${WORKSPACE}/settings/agents`)
  await expect(memberPage.getByRole('dialog', { name: 'Connect an assistant' })).toBeVisible()
  // The sections for admins say who opens them, without their content.
  await memberPage.goto(`/settings/w/${WORKSPACE}/activity`)
  await expect(
    memberPage.getByText(/^Only Ada, who manages .+, can open this page\.$/),
  ).toBeVisible()
  await own.close()
})

test('All projects filters and sorts across workspaces and keeps the sidebar mode on open', async ({
  browser,
}) => {
  const second = await createWorkspace(context.request, 'Directory South', 'directory-south')
  const res = await context.request.post(`/api/v1/workspaces/${second.id}/projects`, {
    data: { name: 'Zephyr', default_level_rank: 10 },
  })
  expect(res.ok()).toBeTruthy()
  const me = await (await context.request.get('/api/v1/auth/me')).json()
  backend('seed_connections.py', workspaceId, launch.id, me.user.id)
  const privateProject = await context.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
    data: { name: 'Private register', visibility: 'private', default_level_rank: 10 },
  })
  expect(privateProject.ok()).toBeTruthy()

  const fresh = await signedIn(browser, ada)
  const mixed = await fresh.newPage()
  await mixed.goto(`/w/${WORKSPACE}/projects`)
  const main = mixed.getByRole('main')
  const table = main.getByRole('table', { name: 'All projects' })
  const ws = main.getByRole('combobox', { name: 'Filter by workspace' })
  await expect(table.getByRole('link', { name: 'Zephyr' })).toBeVisible()
  await ws.selectOption(second.id)
  await expect(table.getByRole('link', { name: 'Launch' })).toHaveCount(0)
  await ws.selectOption('')
  await main.getByRole('button', { name: 'With items to review' }).click()
  await main.getByRole('button', { name: 'Sources needing attention' }).click()
  await expect(table.getByRole('link', { name: 'Launch' })).toBeVisible()
  await expect(table.getByRole('link', { name: 'Zephyr' })).toHaveCount(0)
  await main.getByRole('searchbox').fill('Directory South')
  await expect(main.getByRole('heading', { name: 'No projects match these filters' })).toBeVisible()
  await main.getByRole('button', { name: 'Clear filters' }).click()
  await main.getByRole('radio', { name: 'Flat list' }).click()
  await table.getByRole('button', { name: 'Project', exact: true }).click()
  await expect(table.getByRole('columnheader', { name: 'Project', exact: true })).toHaveAttribute(
    'aria-sort',
    'descending',
  )
  await expect(table.getByRole('row').nth(1)).toContainText('Zephyr')
  await table.getByRole('link', { name: 'Zephyr' }).click()
  await expect(mixed).toHaveURL(/\/w\/directory-south\/p\/zephyr$/)
  await expect(
    mixed.getByRole('button', { name: /Switch workspace.*All workspaces/i }),
  ).toBeVisible()
  await mixed.setViewportSize({ width: 390, height: 844 })
  await mixed.goto(`/w/${WORKSPACE}/projects`)
  await main.getByRole('radio', { name: 'Flat list' }).click()
  await expect(
    table.getByRole('link', { name: 'General Directory South', exact: true }),
  ).toBeVisible()
  await main.getByRole('radio', { name: 'By workspace' }).click()
  await table.getByRole('button', { name: 'Only Directory South', exact: true }).click()
  await expect(mixed).toHaveURL(/\/w\/directory-south\/projects$/)
  await expect(table.getByRole('link', { name: 'Zephyr' })).toBeVisible()
  await expect(table.getByRole('link', { name: 'Launch' })).toHaveCount(0)
  await fresh.close()

  const own = await signedIn(browser, reader)
  const readerPage = await own.newPage()
  await readerPage.goto(`/w/${WORKSPACE}/projects`)
  const directory = readerPage.getByRole('main')
  const search = directory.getByRole('searchbox')
  await expect(directory.getByRole('link', { name: 'Launch' })).toBeVisible()
  await expect(directory).not.toContainText(
    /Zephyr|Directory South|Private register|Needs attention|4 to review/,
  )
  await search.fill('project tabs')
  await directory.getByRole('button', { name: 'Where I can write' }).click()
  await expect(
    directory.getByRole('heading', { name: 'No projects match these filters' }),
  ).toBeVisible()
  await own.close()
})
