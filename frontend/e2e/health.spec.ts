import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { backend, createWorkspace, signInAdmin, watchConsole } from './support'
import { goTo } from './palette'

const WORKSPACE = 'health-lab'

// One story, told in order, in a workspace of its own.
test.describe.configure({ mode: 'serial' })

let context: BrowserContext
let page: Page
let problems: string[]
let workspaceId: string
let projectPath: string
let guideId: string

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext()
  page = await context.newPage()
  problems = watchConsole(page)
  await signInAdmin(context.request)
  workspaceId = (await createWorkspace(context.request, 'Health Lab', WORKSPACE)).id
  const project = (await (
    await context.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
      data: { name: 'Handbook', default_level_rank: 10 },
    })
  ).json()) as { id: string; slug: string }
  projectPath = `/w/${WORKSPACE}/p/${project.slug}`
  const guide = (await (
    await context.request.post(`/api/v1/projects/${project.id}/pages`, {
      data: { title: 'Expense policy', kind: 'doc' },
    })
  ).json()) as { id: string }
  guideId = guide.id
  const content = await context.request.put(`/api/v1/pages/${guideId}/content`, {
    data: { base_version: 0, text: 'Keep receipts for all expenses.' },
  })
  expect(content.ok()).toBe(true)
  await context.request.post(`/api/v1/projects/${project.id}/pages`, {
    data: { title: 'Fresh page', kind: 'doc' },
  })
  // Nobody has touched the policy for a year.
  backend('age_page.py', guideId, '400')
})

test.afterAll(async () => {
  await context?.close()
})

test('a page nobody touched is listed, and confirming it takes it off the list', async () => {
  await page.goto(`/w/${WORKSPACE}`)
  await goTo(page, 'Knowledge health')
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/health$`))
  await expect(page.getByRole('heading', { name: 'Pages to review', level: 2 })).toBeVisible()
  await expect(page.getByText('A page is listed after 180 days')).toBeVisible()

  const list = page.getByRole('list', { name: 'Pages to review' })
  const row = list.getByRole('listitem').filter({ hasText: 'Expense policy' })
  await expect(row).toContainText('Handbook')
  await expect(row).toContainText('Never reviewed')
  await expect(list.getByText('Fresh page')).toHaveCount(0)

  await row.getByRole('button', { name: 'Still accurate' }).click()
  await expect(
    page.getByText('“Expense policy” confirmed as accurate', { exact: true }),
  ).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Everything is up to date' })).toBeVisible()
})

test('the page says when it was reviewed, and an editor can confirm it again', async () => {
  await page.goto(`${projectPath}/pages/${guideId}`)
  await expect(page.getByText(/Reviewed .* by Ada Lovelace/)).toBeVisible()
  await page.getByRole('button', { name: 'Mark as reviewed' }).click()
  await expect(page.getByText('Marked as reviewed', { exact: true })).toBeVisible()
})

test('admins set the threshold, and the list follows it', async () => {
  backend('age_page.py', guideId, '3')
  await context.request.post(`/api/v1/pages/${guideId}/review`)
  await page.goto(`/settings/w/${WORKSPACE}/sharing?open=ws.stale`)
  const line = page.locator('[data-line="ws.stale"]')
  const days = line.getByRole('textbox', { name: 'When a page is old' })
  await days.fill('0')
  await line.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(line.getByText(/^Write a number from 1 to \d+\.$/)).toBeVisible()
  await days.fill('1')
  await line.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(line.getByRole('status')).toContainText('Saved')
  await page.goto(`/w/${WORKSPACE}/health`)
  await expect(page.getByText('A page is listed after 1 day')).toBeVisible()
  // The questions the knowledge base could not answer are the other tab.
  await page.getByRole('link', { name: 'Unanswered questions' }).click()
  await expect(page.getByRole('heading', { name: 'Unanswered questions', level: 2 })).toBeVisible()
})

test('nothing unexpected was logged', () => {
  expect(problems).toEqual([])
})
