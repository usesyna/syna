import { expect, test } from '@playwright/test'
import {
  addMember,
  attemptSuffix,
  createWorkspace,
  signedIn,
  signInAdmin,
  watchConsole,
} from './support'

// Two people at the same table: each sees where the other is and what they change.
test('people see each other on the cells of a table', async ({ page, browser }, testInfo) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const suffix = attemptSuffix(testInfo)
  const slug = `cells${suffix}`
  const workspace = await createWorkspace(request, 'Cells', slug)
  const grace = {
    name: 'Grace Hopper',
    email: `grace-cells${suffix}@example.com`,
    password: 'nanosecond-wire',
  }
  await addMember(request, browser, workspace.id, grace)
  const context = await signedIn(browser, grace)
  const [project] = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const database = await (
    await request.post(`/api/v1/projects/${project.id}/databases`, { data: { title: 'Deals' } })
  ).json()
  const url = `/api/v1/databases/${database.id}`
  await request.post(`${url}/properties`, { data: { name: 'City', type: 'text', config: {} } })
  for (const title of ['Acme', 'Borealis', 'Cobalt'])
    await request.post(`${url}/rows`, { data: { title, values: {} } })

  const address = `/w/${slug}/p/${project.slug}/pages/${database.id}`
  const theirs = await context.newPage()
  await page.goto(address)
  await theirs.goto(address)
  const cell = (target: typeof page, title: string, col: number) =>
    target.locator('[data-row-id]').filter({ hasText: title }).locator(`[data-col="${col}"]`)
  const header = page.getByRole('columnheader', { name: 'City' })
  const last = Number(await header.getAttribute('aria-colindex')) - 1

  await cell(theirs, 'Borealis', 0).click()
  const here = page.locator('[data-people-here]')
  await expect(here).toHaveCount(1)
  await expect(cell(page, 'Borealis', 0)).toHaveAttribute(
    'aria-description',
    'Here now: Grace Hopper',
  )
  // The person never sees themselves.
  await expect(theirs.locator('[data-people-here]')).toHaveCount(0)

  // Grace writes in one row while the first person changes another one and adds a third.
  // The first click opened the name, which is then in a field.
  await theirs.keyboard.press('Escape')
  await cell(theirs, 'Borealis', last).click()
  await theirs.keyboard.type('Tor')
  const [acme] = (await (await request.post(`${url}/query`, { data: {} })).json()).rows
  const city = (await (await request.get(url)).json()).properties.find(
    (prop: { name: string }) => prop.name === 'City',
  ).id
  await request.patch(`/api/v1/database-rows/${acme.id}`, {
    data: { base_version: acme.version, values: { [city]: 'Oslo' } },
  })
  await expect(cell(theirs, acme.title, last)).toHaveText('Oslo')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-light.png` })
  await theirs.keyboard.type('ino')
  await theirs.keyboard.press('Enter')
  await expect(cell(page, 'Borealis', last)).toContainText('Torino')

  if (process.env.SHOT) {
    await page.emulateMedia({ colorScheme: 'dark' })
    await page.screenshot({ path: `${process.env.SHOT}-dark.png` })
    await page.setViewportSize({ width: 360, height: 740 })
    await page.screenshot({ path: `${process.env.SHOT}-phone.png` })
  }

  // Leaving the table takes the name away.
  await theirs.goto(`/w/${slug}`)
  await expect(here).toHaveCount(0)
  expect(problems).toEqual([])
  await context.close()
})
