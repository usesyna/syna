import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { backend, createWorkspace, signInAdmin, watchConsole } from './support'
import { goTo } from './palette'

const WORKSPACE = 'graph-lab'

// One story, told in order, in a workspace of its own.
test.describe.configure({ mode: 'serial' })

let context: BrowserContext
let page: Page
let problems: string[]
let projectPath: string
let projectId: string
let handbookId: string
let policyId: string

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext()
  page = await context.newPage()
  problems = watchConsole(page)
  await signInAdmin(context.request)
  const workspace = await createWorkspace(context.request, 'Graph Lab', WORKSPACE)
  const project = (await (
    await context.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Atlas', default_level_rank: 10 },
    })
  ).json()) as { id: string; slug: string }
  projectId = project.id
  projectPath = `/w/${WORKSPACE}/p/${project.slug}`
  const make = async (title: string) =>
    (
      (await (
        await context.request.post(`/api/v1/projects/${project.id}/pages`, {
          data: { title, kind: 'doc' },
        })
      ).json()) as { id: string }
    ).id
  handbookId = await make('Team handbook')
  policyId = await make('Travel policy')
  // The handbook links to the policy, the way typing a link to it in the editor does.
  backend('link_pages.py', handbookId, policyId)
})

test.afterAll(async () => {
  await context?.close()
})

const canvas = () => page.getByRole('application')
const panel = () => page.getByRole('complementary', { name: 'Details of the selected item' })

test('the graph opens on projects, and a project opens on what is inside it', async () => {
  await page.goto(`/w/${WORKSPACE}`)
  await goTo(page, 'Knowledge graph')
  await expect(canvas()).toHaveAccessibleName('Projects of the workspace')
  const bubble = page.locator(`[data-node="${projectId}"]`)
  await expect(bubble).toContainText('Atlas')
  await expect(bubble).toContainText('2 items')
  await bubble.click()
  await expect(panel().getByRole('heading', { name: 'Atlas' })).toBeVisible()
  await panel().getByRole('button', { name: 'See inside' }).click()
  await expect(page).toHaveURL(new RegExp(`project=${projectId}`))
  await expect(canvas()).toHaveAccessibleName('Items of Atlas and how they connect')
  // The graph is drawn on a canvas: what is in it is found by name, and brought into view.
  const find = page.getByRole('combobox', { name: 'Find something in the graph' })
  await find.fill('travel')
  const hit = page.getByRole('option', { name: /Travel policy/ })
  await expect(hit).toContainText('In this graph')
  await hit.click()
  await expect(panel().getByRole('heading', { name: 'Travel policy' })).toBeVisible()
  await expect(panel().getByRole('button', { name: 'Team handbook' })).toBeVisible()
})

test('from a page to its neighbour, with the keyboard, and back with Escape', async () => {
  await page.goto(`${projectPath}/pages/${handbookId}`)
  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitem', { name: 'Show in graph' }).click()
  await expect(page).toHaveURL(new RegExp(`graph\\?node=page%3A${handbookId}`))
  await expect(canvas()).toHaveAccessibleName('Team handbook and its neighbours')
  await expect(panel().getByRole('heading', { name: 'Team handbook' })).toBeVisible()
  // The edge type is said in words, not only drawn.
  await expect(panel().getByText('Links to')).toBeVisible()
  await expect(panel().getByRole('button', { name: 'Travel policy' })).toBeVisible()

  // Arrow keys move between neighbours: whichever way the neighbour was placed, one of them finds it.
  await canvas().focus()
  for (const key of ['ArrowRight', 'ArrowLeft', 'ArrowDown', 'ArrowUp']) {
    await page.keyboard.press(key)
    if (await panel().getByRole('heading', { name: 'Travel policy' }).isVisible()) break
  }
  await expect(panel().getByRole('heading', { name: 'Travel policy' })).toBeVisible()
  await expect(panel().getByRole('link', { name: 'Open' })).toHaveAttribute(
    'href',
    `${projectPath}/pages/${policyId}`,
  )

  // Space explores from the neighbour; Escape goes back to where we were.
  await page.keyboard.press('Space')
  await expect(page).toHaveURL(new RegExp(`node=page%3A${policyId}`))
  await expect(panel().getByRole('heading', { name: 'Travel policy' })).toBeVisible()
  await expect(panel().getByText('Linked from')).toBeVisible()
  // The keyboard stays on the canvas while the next scene loads.
  await expect(canvas()).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(page).toHaveURL(new RegExp(`node=page%3A${handbookId}`))
})

test('Enter opens the selected page', async () => {
  await page.goto(`/w/${WORKSPACE}/graph?node=page:${handbookId}`)
  await canvas().focus()
  for (const key of ['ArrowRight', 'ArrowLeft', 'ArrowDown', 'ArrowUp']) {
    await page.keyboard.press(key)
    if (await panel().getByRole('heading', { name: 'Travel policy' }).isVisible()) break
  }
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(`${projectPath}/pages/${policyId}`)
})

test('an item that is not there says so, and a phone gets a list', async () => {
  await page.goto(`/w/${WORKSPACE}/graph?node=page:00000000-0000-4000-8000-000000000000`)
  await expect(page.getByRole('heading', { name: "That item isn't in the graph" })).toBeVisible()

  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(`/w/${WORKSPACE}/graph?node=page:${handbookId}`)
  await expect(page.getByRole('application')).toHaveCount(0)
  await expect(page.getByRole('region', { name: 'Team handbook' })).toBeVisible()
  await page.getByRole('button', { name: 'Travel policy' }).click()
  // On a phone the details rise as a sheet.
  await expect(
    page
      .getByRole('dialog', { name: 'Details of the selected item' })
      .getByRole('button', { name: 'Explore from here' }),
  ).toBeVisible()
})

test('nothing unexpected was logged', () => {
  expect(problems).toEqual([])
})
