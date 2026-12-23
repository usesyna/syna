import { expect, test } from '@playwright/test'
import {
  addMember,
  attemptSuffix,
  createWorkspace,
  signedIn,
  signInAdmin,
  watchConsole,
} from './support'

// An admin limits the rows of a database to the people named in them.
test('each person sees the rows that name them', async ({ page, browser }, testInfo) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const suffix = attemptSuffix(testInfo)
  const slug = `rows${suffix}`
  const workspace = await createWorkspace(request, 'Rows', slug)
  const grace = {
    name: 'Grace Hopper',
    email: `grace-rows${suffix}@example.com`,
    password: 'nanosecond-wire',
  }
  await addMember(request, browser, workspace.id, grace)
  const context = await signedIn(browser, grace)
  const graceId = (await (await context.request.get('/api/v1/auth/me')).json()).user.id
  const [project] = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const database = await (
    await request.post(`/api/v1/projects/${project.id}/databases`, { data: { title: 'Deals' } })
  ).json()
  const url = `/api/v1/databases/${database.id}`
  const address = `/w/${slug}/p/${project.slug}/pages/${database.id}`

  // Without a person property there is nothing to limit the rows by.
  await page.goto(address)
  const open = async () => {
    await page.getByRole('button', { name: 'View settings' }).click()
    await page.getByRole('button', { name: /^Who sees the rows/ }).click()
    return page.getByRole('dialog', { name: 'Who sees the rows' })
  }
  let dialog = await open()
  await expect(dialog.getByRole('radio', { name: /Only the people named/ })).toBeDisabled()
  await dialog.getByRole('button', { name: 'Cancel' }).click()

  await request.post(`${url}/properties`, { data: { name: 'Owner', type: 'person', config: {} } })
  const found = await (await request.get(url)).json()
  const owner = found.properties.find((prop: { name: string }) => prop.name === 'Owner').id
  const assigned = await request.post(`${url}/rows`, {
    data: { title: 'Grace deal', values: { [owner]: [graceId] } },
  })
  expect(assigned.ok()).toBe(true)
  await request.post(`${url}/rows`, { data: { title: 'Board deal', values: {} } })

  const theirs = await context.newPage()
  await theirs.goto(address)
  const row = (target: typeof page, title: string) =>
    target.locator('[data-row-id]').filter({ hasText: title })
  await expect(row(theirs, 'Board deal')).toBeVisible()

  await page.reload()
  dialog = await open()
  await dialog.getByRole('radio', { name: /Only the people named/ }).click()
  await expect(dialog.getByRole('checkbox', { name: 'Owner' })).toBeChecked()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-dialog.png` })
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog).toBeHidden()
  await expect(page.getByText(/^Each row is visible only to/)).toBeVisible()
  await expect(row(page, 'Board deal')).toBeVisible()

  // The open table of the other person follows without a reload.
  await expect(row(theirs, 'Board deal')).toBeHidden()
  await expect(row(theirs, 'Grace deal')).toBeVisible()
  await expect(theirs.getByText(/^You see only the rows that name you/)).toBeVisible()
  if (process.env.SHOT) await theirs.screenshot({ path: `${process.env.SHOT}-theirs.png` })

  dialog = await open()
  await dialog.getByRole('radio', { name: /^Everyone/ }).click()
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(row(theirs, 'Board deal')).toBeVisible()
  await context.close()
  expect(problems).toEqual([])
})
