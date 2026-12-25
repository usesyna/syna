import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

const WORKSPACE = 'export-lab'

// One story, told in order, in a workspace of its own.
test.describe.configure({ mode: 'serial' })

let context: BrowserContext
let page: Page
let problems: string[]
let projectSlug: string

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext()
  page = await context.newPage()
  problems = watchConsole(page)
  await signInAdmin(context.request)
  const workspace = await createWorkspace(context.request, 'Export Lab', WORKSPACE)
  const project = (await (
    await context.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Field notes', default_level_rank: 10 },
    })
  ).json()) as { id: string; slug: string }
  projectSlug = project.slug
  const created = await context.request.post(`/api/v1/projects/${project.id}/pages`, {
    data: { title: 'Trip report', kind: 'doc' },
  })
  expect(created.ok()).toBe(true)
})

test.afterAll(async () => {
  await context?.close()
})

async function downloadFirst() {
  const row = page.getByRole('list', { name: 'Already made' }).getByRole('listitem').first()
  const link = row.getByRole('link', { name: 'Download' })
  await expect(link).toBeVisible({ timeout: 60_000 })
  const [download] = await Promise.all([page.waitForEvent('download'), link.click()])
  expect(download.suggestedFilename()).toMatch(/\.zip$/)
  const path = await download.path()
  // A zip starts with "PK".
  expect(readFileSync(path).subarray(0, 2).toString()).toBe('PK')
  return row
}

test('the workspace is exported and the zip is downloaded', async () => {
  await page.goto(`/settings/w/${WORKSPACE}/sharing?open=ws.export`)
  await expect(page.getByText(/Comments, your questions to Syna, .* stay out/)).toBeVisible()
  await expect(page.getByRole('list', { name: 'Already made' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Prepare the file' }).click()
  await expect(
    page
      .getByRole('progressbar', { name: 'Preparing the file, you can leave' })
      .or(page.getByRole('list', { name: 'Already made' })),
  ).toBeVisible()
  const row = await downloadFirst()
  await expect(row).toContainText('You can download it until')
  await expect(row).toContainText('1 page')
})

test('one project is exported from its settings', async () => {
  await page.goto(`/settings/w/${WORKSPACE}/p/${projectSlug}?open=project.export`)
  await expect(page.getByText('A zip file of this project')).toBeVisible()
  // The workspace export made above belongs to the workspace, not to the project.
  const prepare = page.getByRole('button', { name: 'Prepare the file' })
  await expect(prepare).toBeEnabled()
  await expect(page.getByRole('list', { name: 'Already made' })).toHaveCount(0)
  await prepare.click()
  await downloadFirst()
})

test('nothing unexpected was logged', () => {
  expect(problems).toEqual([])
})
