import { expect, test } from '@playwright/test'
import type { APIRequestContext, Page } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

async function create<T = { id: string }>(
  request: APIRequestContext,
  path: string,
  data: object,
): Promise<T> {
  const response = await request.post(`/api/v1/${path}`, { data })
  expect(response.ok(), await response.text()).toBe(true)
  return response.json()
}

/** Puts a view of a database in the page open, from the slash menu. */
async function embedView(page: Page, database: string, view: string) {
  const editor = page.locator('.bn-editor[contenteditable="true"]')
  await editor.locator('.bn-inline-content').first().click()
  await page.keyboard.insertText('Open tasks')
  await page.keyboard.press('Enter')
  await page.keyboard.type('/database')
  await page.getByRole('option', { name: /^Linked view of a database/ }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('button', { name: database }).click()
  await dialog.getByRole('button', { name: view }).click()
  return editor.locator('[data-content-type="databaseView"]')
}

// One view of the tasks, put in the page of every client, shows the tasks of that client.
test('a view filtered by this page follows the page, makes rows for it, and can be locked', async ({
  page,
}) => {
  test.setTimeout(90_000)
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Clients', 'this-page')
  const project = await create<{ id: string; slug: string }>(
    request,
    `workspaces/${workspace.id}/projects`,
    { name: 'Work', visibility: 'workspace', default_level_rank: 10, fact_review_mode: 'auto' },
  )
  const pages = `/w/${workspace.slug}/p/${project.slug}/pages`
  const clients = await create(request, `projects/${project.id}/databases`, { title: 'Clients' })
  const tasks = await create(request, `projects/${project.id}/databases`, { title: 'Tasks' })
  const client = await create(request, `databases/${tasks.id}/properties`, {
    name: 'Client',
    type: 'relation',
    config: { database_id: clients.id, two_way: true },
  })
  const acme = await create(request, `databases/${clients.id}/rows`, { title: 'Acme' })
  const zulu = await create(request, `databases/${clients.id}/rows`, { title: 'Zulu' })
  for (let index = 1; index <= 9; index += 1) {
    await create(request, `databases/${tasks.id}/rows`, {
      title: `Acme task number ${index} with a rather long title that needs the whole line`,
      values: { [client.id]: [acme.id] },
    })
  }
  await create(request, `databases/${tasks.id}/rows`, {
    title: 'Zulu task',
    values: { [client.id]: [zulu.id] },
  })
  const view = await create(request, `databases/${tasks.id}/views`, { name: 'Of the client' })

  // The filter is made on the page of the database, where it has no page to stand for.
  await page.goto(`${pages}/${tasks.id}?v=${view.id}`)
  await page.getByRole('button', { name: /^Filter/ }).click()
  await page.getByRole('button', { name: 'Add a condition' }).click()
  await page.getByLabel('Property', { exact: true }).selectOption({ label: 'Client' })
  await page
    .getByRole('combobox', { name: 'Value', exact: true })
    .selectOption({ label: 'This page' })
  await page.keyboard.press('Escape')
  await expect(
    page.getByText('This view shows the rows related to the page it is in.'),
  ).toBeVisible()
  await expect(page.locator('[data-database-row-id]')).toHaveCount(0)
  await page.getByRole('button', { name: 'Save for everyone' }).click()
  await expect(page.getByRole('button', { name: 'Save for everyone' })).toHaveCount(0)
  await page.screenshot({ path: test.info().outputPath('1-database.png') })

  await page.goto(`${pages}/${zulu.id}`)
  let embed = await embedView(page, 'Tasks', 'Of the client')
  await expect(embed.getByText('Zulu task')).toBeVisible()
  await expect(embed.getByText(/Acme task/)).toHaveCount(0)
  await expect(embed.getByRole('tab')).toHaveCount(0)

  await page.goto(`${pages}/${acme.id}`)
  embed = await embedView(page, 'Tasks', 'Of the client')
  await expect(embed.getByText(/Acme task number/)).toHaveCount(9)
  await expect(embed.getByText('Zulu task')).toHaveCount(0)

  // A row made there belongs to the client.
  const made = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' &&
      response.url().endsWith(`/databases/${tasks.id}/rows`),
  )
  await embed
    .getByRole('toolbar', { name: 'View options' })
    .getByRole('button', { name: 'New', exact: true })
    .click()
  const row = (await (await made).json()) as { values: Record<string, { id: string }[]> }
  expect(row.values[client.id]!.map((item) => item.id)).toEqual([acme.id])
  await page.reload()

  // Locked, it is still filtered for oneself but no longer set up.
  embed = page.locator('[data-content-type="databaseView"]')
  await expect(embed.getByText(/Acme task number/)).toHaveCount(9)
  await embed.hover()
  await embed.getByRole('button', { name: 'Lock view' }).click()
  await expect(embed.getByRole('button', { name: 'Unlock view' })).toBeVisible()
  await expect(embed.getByRole('button', { name: 'View settings' })).toHaveCount(0)
  await expect(embed.getByRole('button', { name: /^Filter/ })).toBeVisible()

  // Many related rows fold to the first six, with their whole titles.
  const more = page.getByRole('button', { name: /^\d+ more$/ })
  await expect(more).toBeVisible()
  await page.screenshot({ path: test.info().outputPath('2-client.png'), fullPage: true })
  await more.click()
  await expect(page.getByRole('button', { name: 'Show fewer' })).toBeVisible()

  // The page of a client, kept as a template, is the page of the next one.
  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitem', { name: 'Save as template' }).click()
  await expect(
    page.getByText('New rows can start from this page, views included.').first(),
  ).toBeVisible()
  await page.goto(`${pages}/${clients.id}`)
  await page.getByRole('button', { name: 'New from a template' }).click()
  const started = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' &&
      response.url().endsWith(`/databases/${clients.id}/rows`),
  )
  await page.getByRole('menuitem', { name: 'Acme' }).click()
  const yankee = (await (await started).json()) as { id: string }
  await create(request, `databases/${tasks.id}/rows`, {
    title: 'Yankee task',
    values: { [client.id]: [yankee.id] },
  })
  await page.goto(`${pages}/${yankee.id}`)
  embed = page.locator('[data-content-type="databaseView"]')
  await expect(embed.getByText('Yankee task')).toBeVisible()
  await expect(embed.getByText(/Acme task number/)).toHaveCount(0)
  await page.screenshot({ path: test.info().outputPath('3-template.png') })
  expect(problems).toEqual([])
})
