import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

const PIXEL = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mPs6en5DwAFfgKK4o3n1QAAAABJRU5ErkJggg==',
  'base64',
)

// Rows on a map: a place written, looked up and seen. No outside service is reached.
test('rows with a place are pins on a map', async ({ page }) => {
  const problems = watchConsole(page)
  if (!process.env.REAL_TILES)
    await page.route('https://tile.openstreetmap.org/**', (route) =>
      route.fulfill({ contentType: 'image/png', body: PIXEL }),
    )
  await page.route('**/api/v1/databases/*/places?**', (route) => {
    const query = new URL(route.request().url()).searchParams.get('query')
    return route.fulfill({
      json: query === 'Milano' ? [{ name: 'Milano, Italia', lat: 45.4642, lng: 9.19 }] : [],
    })
  })
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Sites', 'sites')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const sites = await (
    await request.post(`/api/v1/projects/${projects[0].id}/databases`, { data: { title: 'Sites' } })
  ).json()
  const url = `/api/v1/databases/${sites.id}`
  await request.post(`${url}/properties`, { data: { name: 'Where', type: 'place' } })
  const where = (await (await request.get(url)).json()).properties.find(
    (prop: { name: string }) => prop.name === 'Where',
  ).id
  for (const [title, place] of [
    ['Torino office', 'Torino (45.0703, 7.6869)'],
    ['Torino store', 'Torino (45.0705, 7.687)'],
    ['Roma office', 'Roma (41.9028, 12.4964)'],
    ['Milano office', 'Milano'],
    ['Somewhere', null],
  ])
    await request.post(`${url}/rows`, { data: { title, values: { [where!]: place } } })
  await page.goto(`/w/sites/p/${projects[0].slug}/pages/${sites.id}`)
  const cell = (row: number) => page.locator(`[data-cell][data-row="${row}"][data-col="1"]`)
  await expect(cell(0)).toHaveText('Torino')

  // An address is looked up when asked, and kept with its position.
  await cell(4).click()
  await page.getByRole('textbox', { name: 'Place' }).fill('Milano')
  await page.keyboard.press('Enter')
  await page.getByRole('button', { name: 'Milano, Italia' }).click()
  await expect(cell(4)).toHaveText('Milano, Italia')

  await request.post(`${url}/views`, { data: { name: 'Where they are', layout: 'map' } })
  await page.reload()
  await page.getByRole('tab', { name: 'Where they are' }).click()
  await expect(page.getByRole('region', { name: 'Map of Where' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Roma office' })).toBeVisible()
  await page.getByRole('button', { name: 'Find them on the map' }).click()
  await expect(page.getByText('no position yet')).toBeHidden()
  await expect(page.getByRole('button', { name: '2 rows here' }).first()).toBeVisible()
  await page.getByRole('button', { name: 'Roma office' }).click()
  const chosen = page.getByRole('list', { name: 'Rows of this pin' })
  await expect(chosen.getByRole('button', { name: 'Roma office' })).toBeVisible()
  if (process.env.SHOT) {
    await page.waitForTimeout(process.env.REAL_TILES ? 2500 : 300)
    await page.screenshot({ path: `${process.env.SHOT}-map.png` })
    await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'dark'))
    await page.waitForTimeout(300)
    await page.screenshot({ path: `${process.env.SHOT}-map-dark.png` })
  }
  expect(problems).toEqual([])
})
