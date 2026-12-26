import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, ada, createWorkspace, signInAdmin, watchConsole } from './support'

// Flows the server now guards: moving content to a wider audience, publishing what a
// preview showed, and reading the log of the workspace. One workspace of its own.
test.describe.configure({ mode: 'serial' })

const bob = { name: 'Bob Moses', email: 'bob.moses@example.com', password: 'sturdy-ladders' }
const INTERNAL = 10

let adaContext: BrowserContext
let page: Page
let problems: string[]
let workspaceId: string
let slug: string
let openProject: { id: string; slug: string }
let closedProject: { id: string; slug: string }

async function createProject(name: string, visibility: 'workspace' | 'private') {
  const response = await adaContext.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
    data: { name, visibility, default_level_rank: INTERNAL, fact_review_mode: 'auto' },
  })
  expect(response.ok()).toBe(true)
  return (await response.json()) as { id: string; slug: string }
}

test.beforeAll(async ({ browser }) => {
  adaContext = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  await signInAdmin(adaContext.request)
  const workspace = await createWorkspace(adaContext.request, 'Access Flows', 'access-flows')
  workspaceId = workspace.id
  slug = workspace.slug
  const settings = await adaContext.request.patch(`/api/v1/workspaces/${workspaceId}/settings`, {
    data: { public_links: 'editors' },
  })
  expect(settings.ok()).toBe(true)
  openProject = await createProject('Open desk', 'workspace')
  closedProject = await createProject('Closed desk', 'private')
  await addMember(adaContext.request, browser, workspaceId, bob, 'editor')
  page = await adaContext.newPage()
  problems = watchConsole(page)
})

test.afterAll(async () => {
  await adaContext?.close()
})

test('moving a page to a wider project shows who gains access, then asks to confirm', async () => {
  const created = await adaContext.request.post(`/api/v1/projects/${closedProject.id}/pages`, {
    data: { title: 'Board memo' },
  })
  const memo = (await created.json()) as { id: string }
  await page.goto(`/w/${slug}/p/${closedProject.slug}/pages/${memo.id}`)
  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitem', { name: 'Move to…' }).click()
  const dialog = page.getByRole('dialog', { name: 'Move “Board memo”' })
  await dialog.getByRole('radio', { name: 'Top level of Open desk' }).check()
  await expect(dialog).toContainText('1 more person will be able to open this page')
  await expect(dialog.getByRole('listitem').filter({ hasText: 'Editor' })).toBeVisible()
  // Nobody is named: only roles and clearances.
  await expect(dialog).not.toContainText(bob.name)
  await dialog.getByRole('button', { name: 'Move and share' }).click()
  await expect(dialog).toBeHidden()
  await expect
    .poll(async () => {
      const moved = await (await adaContext.request.get(`/api/v1/pages/${memo.id}`)).json()
      return moved.project_id
    })
    .toBe(openProject.id)
})

test('a move that widens nothing goes through without a question', async () => {
  const created = await adaContext.request.post(`/api/v1/projects/${openProject.id}/pages`, {
    data: { title: 'Lunch rota' },
  })
  const rota = (await created.json()) as { id: string }
  await page.goto(`/w/${slug}/p/${openProject.slug}/pages/${rota.id}`)
  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitem', { name: 'Move to…' }).click()
  const dialog = page.getByRole('dialog', { name: 'Move “Lunch rota”' })
  await dialog.getByRole('radio', { name: 'Top level of Closed desk' }).check()
  await expect(dialog.getByRole('button', { name: 'Move here' })).toBeEnabled()
  await expect(dialog).not.toContainText('will be able to open')
  await dialog.getByRole('button', { name: 'Move here' }).click()
  await expect(dialog).toBeHidden()
})

test('moving a whiteboard to a wider project shows who gains access first', async () => {
  const created = await adaContext.request.post(
    `/api/v1/projects/${closedProject.id}/whiteboards`,
    {
      data: { title: 'Floor plan' },
    },
  )
  const board = (await created.json()) as { id: string }
  await page.goto(`/w/${slug}/p/${closedProject.slug}/whiteboards/${board.id}`)
  await expect(page.locator('.excalidraw .interactive')).toBeVisible()
  await page.getByRole('button', { name: 'Whiteboard actions' }).click()
  await page.getByRole('menuitem', { name: 'Move to…' }).click()
  const dialog = page.getByRole('dialog', { name: 'Move “Floor plan”' })
  await dialog.getByRole('radio', { name: /Open desk/ }).check()
  await expect(dialog).toContainText('1 more person will be able to open this whiteboard')
  await dialog.getByRole('button', { name: 'Move and share' }).click()
  await expect(dialog).toBeHidden()
  await expect
    .poll(async () => {
      const moved = await (await adaContext.request.get(`/api/v1/whiteboards/${board.id}`)).json()
      return moved.project_id
    })
    .toBe(openProject.id)
})

test('publishing after the page changed shows the fresh list and asks again', async () => {
  const created = await adaContext.request.post(`/api/v1/projects/${openProject.id}/pages`, {
    data: { title: 'Press kit' },
  })
  const kit = (await created.json()) as { id: string }
  await page.goto(`/w/${slug}/p/${openProject.slug}/pages/${kit.id}`)
  await page.getByRole('button', { name: 'Share', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Share', exact: true })
  await dialog.getByRole('tab', { name: 'On the web' }).click()
  await expect(dialog).toContainText('Press kit')
  await expect(dialog).toContainText('Internal')
  // Somebody raises the page while the dialog is open: the preview no longer matches.
  const raised = await adaContext.request.put(`/api/v1/pages/${kit.id}/level`, {
    data: { level_rank: 20, dry_run: false, confirm_lowering: false },
  })
  expect(raised.ok()).toBe(true)
  await dialog.getByRole('button', { name: 'Publish' }).click()
  await expect(dialog.getByText('This changed while you looked.')).toBeVisible()
  await expect(dialog).toContainText('Restricted')
  await dialog.getByRole('button', { name: 'Publish' }).click()
  await expect(dialog.getByText('Public.')).toBeVisible()
  const link = await (await adaContext.request.get(`/api/v1/pages/${kit.id}/public-link`)).json()
  expect(link.published).toBe(true)
})

test('the activity log names the channels itself', async () => {
  const created = await adaContext.request.post(`/api/v1/projects/${openProject.id}/channels`, {
    data: { name: 'launch-room' },
  })
  expect(created.ok()).toBe(true)
  await page.goto(`/settings/w/${slug}/activity`)
  await expect(page.getByText(`${ada.name} created #launch-room`)).toBeVisible()
  expect(problems).toEqual([])
})
