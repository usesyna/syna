import { expect, test } from '@playwright/test'
import { attemptSuffix, createWorkspace, signInAdmin, watchConsole } from './support'

// The databases of a project on one canvas, with what relates them.
test('the map of a project shows its databases and their relations', async ({ page }, testInfo) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const slug = `map${attemptSuffix(testInfo)}`
  const workspace = await createWorkspace(request, 'Map', slug)
  const [project] = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const other = await (
    await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Finance', default_level_rank: 10 },
    })
  ).json()
  const create = async (title: string, where = project.id) =>
    (await request.post(`/api/v1/projects/${where}/databases`, { data: { title } })).json()
  const add = (id: string, name: string, type: string, config = {}) =>
    request.post(`/api/v1/databases/${id}/properties`, { data: { name, type, config } })

  const clients = await create('Clients')
  // One database has nothing to be related to.
  await page.goto(`/w/${slug}/p/${project.slug}/overview`)
  await expect(page.getByRole('link', { name: 'Clients' }).last()).toBeVisible()
  await expect(page.getByRole('link', { name: 'Map of the databases' })).toHaveCount(0)

  const deals = await create('Deals')
  const people = await create('People')
  const invoices = await create('Invoices', other.id)
  await create('Meeting rooms')
  for (const [id, name, type] of [
    [clients.id, 'City', 'text'],
    [clients.id, 'Sector', 'select'],
    [deals.id, 'Value', 'number'],
    [deals.id, 'Stage', 'select'],
    [people.id, 'Mail', 'email'],
  ])
    await add(id!, name!, type!)
  const to = (database: { id: string }, two_way = false) => ({ database_id: database.id, two_way })
  await add(deals.id, 'Client', 'relation', to(clients, true))
  await add(people.id, 'Works at', 'relation', to(clients))
  await add(deals.id, 'Invoice', 'relation', to(invoices))
  await add(people.id, 'Manager', 'relation', to(people))
  for (const title of ['Acme', 'Borealis'])
    await request.post(`/api/v1/databases/${clients.id}/rows`, { data: { title } })

  await page.reload()
  await page.getByRole('link', { name: 'Map of the databases' }).click()
  const canvas = page.getByRole('application', { name: 'Map of the databases of General' })
  await expect(canvas.getByRole('article')).toHaveCount(5)
  const card = (title: string) =>
    page.getByRole('article').filter({ has: page.getByRole('link', { name: title, exact: true }) })
  await expect(card('Clients')).toContainText('2 rows')
  await expect(card('Deals').getByRole('listitem').filter({ hasText: 'Client' })).toContainText(
    'Clients',
  )
  await expect(card('Invoices')).toContainText('Finance')
  await expect(canvas.locator('svg path[fill="none"]')).toHaveCount(4)

  const shot = async (name: string) => {
    if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-${name}.png` })
  }
  await shot('light')
  await card('Deals').getByRole('link').hover()
  await shot('hover')
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.waitForTimeout(process.env.SHOT ? 600 : 0)
  await shot('dark')

  await page.setViewportSize({ width: 360, height: 740 })
  await expect(page.getByRole('application')).toHaveCount(0)
  await expect(page.getByRole('article')).toHaveCount(5)
  await shot('phone')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  )

  await card('Deals').getByRole('link').click()
  await expect(page).toHaveURL(new RegExp(`/pages/${deals.id}$`))
  expect(problems).toEqual([])
})
