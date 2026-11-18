import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, backend, createWorkspace, signInAdmin, signedIn, watchConsole } from './support'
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

test('an admin walks the eight tabs of a project while its header stays', async () => {
  const base = `/w/${WORKSPACE}/p/${launch.slug}`
  await page.goto(base)
  const header = page.getByRole('heading', { name: 'Launch', level: 1 })
  await expect(header).toBeVisible()
  // Marks the header: a remount while switching tabs would lose the mark.
  await header.evaluate((element) => element.setAttribute('data-kept', 'yes'))
  const bar = tabs(page, 'Sections of Launch')
  await expect(bar.getByRole('link')).toHaveText([
    'Overview',
    /^Review inbox/,
    'Memories',
    'Automations',
    'Sources',
    'Health',
    'Graph',
    'Settings',
  ])
  await expect(bar.getByRole('link', { name: 'Overview' })).toHaveAttribute('aria-current', 'page')

  for (const [name, path] of [
    ['Review inbox', 'review'],
    ['Memories', 'memories'],
    ['Automations', 'automations'],
    ['Sources', 'sources'],
    ['Health', 'health'],
    ['Graph', 'graph'],
    ['Settings', 'settings'],
  ] as const) {
    await bar.getByRole('link', { name: new RegExp(`^${name}`) }).click()
    await expect(page).toHaveURL(new RegExp(`${base}/${path}$`))
    await expect(bar.getByRole('link', { name: new RegExp(`^${name}`) })).toHaveAttribute(
      'aria-current',
      'page',
    )
    await expect(header).toHaveAttribute('data-kept', 'yes')
  }
  // The settings of the project live in its tab, with the same form as before.
  await expect(page.getByRole('textbox', { name: 'Project name' })).toHaveValue('Launch')

  // Back and forward walk the tabs too.
  await page.goBack()
  await expect(page).toHaveURL(new RegExp(`${base}/graph$`))
  await page.goForward()
  await expect(page).toHaveURL(new RegExp(`${base}/settings$`))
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
  const list = page.getByRole('list', { name: 'All projects' })
  await expect(list.getByRole('listitem').filter({ hasText: 'Launch' })).toContainText(
    '4 to review',
  )
  await expect(list.getByRole('listitem').filter({ hasText: 'Quiet' })).not.toContainText(
    'to review',
  )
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

test('the old settings addresses lead to the new places', async () => {
  await page.goto(`/w/${WORKSPACE}/settings/projects`)
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/projects$`))
  await page.goto(`/w/${WORKSPACE}/settings/projects/${launch.slug}`)
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/p/${launch.slug}/settings$`))
  await expect(page.getByRole('textbox', { name: 'Project name' })).toHaveValue('Launch')
  await page.goto(`/connect-agent?workspace=${WORKSPACE}`)
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/settings/agents$`))
  // The settings have no Projects section any more.
  const settings = page.getByRole('navigation', { name: 'Workspace settings' })
  await expect(settings.getByRole('link', { name: 'Projects' })).toHaveCount(0)
  await expect(settings.getByRole('link', { name: 'Agents' })).toHaveAttribute(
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
    'Memories',
    'Graph',
  ])
  await expect(tabs(readerPage, 'Sections of all projects')).toHaveCount(0)
  await readerPage.goto(`/w/${WORKSPACE}/p/${launch.slug}/review`)
  await expect(readerPage.getByRole('heading', { name: 'Reviewing is for editors' })).toBeVisible()
  await readerPage.goto(`/w/${WORKSPACE}/p/${launch.slug}/health`)
  await expect(readerPage.getByRole('heading', { name: 'For editors and admins' })).toBeVisible()
  await readerPage.goto(`/w/${WORKSPACE}/p/${launch.slug}/settings`)
  await expect(
    readerPage.getByRole('heading', {
      name: 'Only the people who manage this project can change it',
    }),
  ).toBeVisible()
  await readerPage.goto(`/w/${WORKSPACE}/projects`)
  await expect(tabs(readerPage, 'Sections of all projects').getByRole('link')).toHaveText([
    'Overview',
    'Memories',
    'Graph',
  ])
  await expect(readerPage.getByRole('button', { name: 'New project' })).toHaveCount(0)
  await own.close()
})

test('a member opens People and Connect an agent from the settings', async ({ browser }) => {
  const own = await signedIn(browser, writer)
  const memberPage = await own.newPage()
  await memberPage.goto(`/w/${WORKSPACE}/settings`)
  await expect(memberPage).toHaveURL(new RegExp(`/w/${WORKSPACE}/people$`))
  await expect(memberPage.getByRole('heading', { name: 'People', level: 1 })).toBeVisible()
  // For a member People is the list of colleagues, not a page of the settings.
  const settings = memberPage.getByRole('navigation', { name: 'Workspace settings' })
  await expect(settings).toHaveCount(0)
  await memberPage.goto(`/w/${WORKSPACE}/settings/agents`)
  // Nor is connecting an agent: both are plain pages, without the tabs of the settings.
  await expect(settings).toHaveCount(0)
  await expect(
    memberPage.getByRole('heading', { name: 'Connect an agent', level: 1 }),
  ).toBeVisible()
  // The sections for admins still answer as before.
  await memberPage.goto(`/w/${WORKSPACE}/settings/levels`)
  await expect(
    memberPage.getByRole('heading', { name: 'Only owners and admins can change settings' }),
  ).toBeVisible()
  await own.close()
})
