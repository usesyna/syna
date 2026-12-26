import { expect, test } from '@playwright/test'
import { backend, createWorkspace, signInAdmin, watchConsole } from './support'

// The pull requests that name a row show in its cell and move its status as they merge.
test('pull requests follow the rows they name', async ({ page }) => {
  test.setTimeout(120_000)
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Web team', 'web-team')
  const me = await (await request.get('/api/v1/auth/me')).json()
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const tasks = await (
    await request.post(`/api/v1/projects/${projects[0].id}/databases`, { data: { title: 'Tasks' } })
  ).json()
  const url = `/api/v1/databases/${tasks.id}`
  await request.post(`${url}/properties`, { data: { name: 'Status', type: 'status' } })
  for (const title of ['Sign in page', 'Dark theme', 'Release notes'])
    await request.post(`${url}/rows`, { data: { title } })

  await page.goto(`/w/web-team/p/${projects[0].slug}/pages/${tasks.id}`)
  const table = page.getByRole('grid')
  await expect(table.getByText('Sign in page')).toBeVisible()
  await table.getByRole('button', { name: /Add a property/ }).click()
  await page.getByRole('option', { name: 'Pull requests' }).click()
  const dialog = page.getByRole('dialog')
  // Without an ID column, the prefix that names the rows is asked here.
  await dialog.getByLabel('Prefix').fill('web')
  await dialog.getByLabel('Move a column').selectOption({ label: 'Status' })
  await dialog.getByLabel('When one opens').selectOption({ label: 'In progress' })
  await dialog.getByLabel('When one merges').selectOption({ label: 'Done' })
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-dialog.png` })
  await dialog.getByRole('button', { name: 'Add property' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(table.getByText('WEB-1')).toBeVisible()

  const user = (me.user ?? me).id as string
  const seed = (pulls: object[]) =>
    backend('seed_pull_requests.py', workspace.id, projects[0].id, user, JSON.stringify(pulls))
  seed([
    { number: 41, title: 'WEB-1 sign in with a passkey' },
    { number: 42, title: 'Colours', branch: 'ada/web-2-dark-theme', draft: true },
  ])
  const first = table.getByRole('row').filter({ hasText: 'Sign in page' })
  await expect(first.getByRole('link', { name: /acme\/web#41 .* · Open/ })).toBeVisible({
    timeout: 30_000,
  })
  await expect(first).toContainText('In progress', { timeout: 30_000 })
  await expect(table.getByRole('link', { name: /#42 Colours · Draft/ })).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-table.png` })

  seed([{ number: 41, title: 'WEB-1 sign in with a passkey', state: 'closed', merged: true }])
  await expect(first).toContainText('Done', { timeout: 30_000 })
  await expect(first.getByRole('link', { name: /· Merged/ })).toBeVisible()

  const rows = await (await request.post(`${url}/query`, { data: {} })).json()
  const row = rows.rows.find((item: { title: string }) => item.title === 'Sign in page')
  await page.goto(`/w/web-team/p/${projects[0].slug}/pages/${row.id}`)
  await expect(page.getByRole('link', { name: /#41 .* · Merged/ })).toBeVisible()
  if (process.env.SHOT) {
    await page.emulateMedia({ colorScheme: 'dark' })
    await page.setViewportSize({ width: 360, height: 740 })
    await page.waitForTimeout(600)
    await page.screenshot({ path: `${process.env.SHOT}-row-phone.png` })
  }
  expect(problems).toEqual([])
})
