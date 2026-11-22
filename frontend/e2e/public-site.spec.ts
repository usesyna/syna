import { expect, test } from '@playwright/test'
import type { APIResponse } from '@playwright/test'
import { createWorkspace, signInAdmin } from './support'

async function created(response: APIResponse): Promise<{ id: string; slug: string }> {
  expect(response.ok(), await response.text()).toBe(true)
  return response.json()
}

test('publish a project, browse and search anonymously, then withdraw the complete site', async ({
  browser,
  page,
  request,
}) => {
  await signInAdmin(request)
  await page.context().addCookies((await request.storageState()).cookies)
  const workspace = await createWorkspace(request, 'Site publishing', 'site-publishing')
  expect(
    (
      await request.patch(`/api/v1/workspaces/${workspace.id}/settings`, {
        data: { public_links: 'editors' },
      })
    ).ok(),
  ).toBe(true)
  const project = await created(
    await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Field guide', default_level_rank: 0 },
    }),
  )
  const api = `/api/v1/projects/${project.id}`
  const parent = await created(
    await request.post(`${api}/pages`, { data: { title: 'Getting started' } }),
  )
  const child = await created(
    await request.post(`${api}/pages`, {
      data: { title: 'First steps', parent_id: parent.id },
    }),
  )
  expect(
    (
      await request.put(`/api/v1/pages/${child.id}/content`, {
        data: { base_version: 0, text: 'Bring a waterproof notebook.' },
      })
    ).ok(),
  ).toBe(true)
  const outside = await created(
    await request.post(`${api}/pages`, {
      data: { title: 'Confidential itinerary', level_rank: 20 },
    }),
  )
  const database = await created(
    await request.post(`${api}/databases`, { data: { title: 'Packing list' } }),
  )
  await created(
    await request.post(`/api/v1/databases/${database.id}/rows`, { data: { title: 'Rain jacket' } }),
  )
  const board = await created(
    await request.post(`${api}/whiteboards`, { data: { title: 'Route sketch' } }),
  )
  const scene = await request.put(`/api/v1/whiteboards/${board.id}/scene`, {
    data: {
      base_version: 0,
      elements: [
        {
          id: 'outside',
          type: 'rectangle',
          x: 0,
          y: 0,
          width: 200,
          height: 80,
          link: `/pages/${outside.id}`,
        },
      ],
    },
  })
  expect(scene.ok(), await scene.text()).toBe(true)

  await page.goto(`/w/${workspace.slug}/p/${project.slug}`)
  await page.getByRole('link', { name: 'Site', exact: true }).click()
  await page.getByRole('button', { name: 'Preview audience' }).click()
  const preview = page.getByRole('dialog', { name: 'Who can read this site?' })
  await expect(preview.getByText('First steps')).toBeVisible()
  await expect(preview.getByText('Confidential itinerary')).toHaveCount(0)
  await preview.getByRole('checkbox').check()
  await preview.getByRole('button', { name: 'Publish site', exact: true }).click()
  await expect(page.getByRole('link', { name: 'Open site' })).toBeVisible()

  const anonymous = await browser.newContext()
  try {
    const reader = await anonymous.newPage()
    await reader.clock.install()
    const path = `/s/${project.slug}`
    await test.step('load the public home in a fresh browser context', async () => {
      expect((await reader.goto(path))?.status()).toBe(200)
      await expect(reader.getByRole('heading', { level: 1, name: 'Field guide' })).toBeVisible()
    })
    const nav = reader.getByRole('navigation', { name: 'Site navigation', exact: true })
    await nav.getByRole('link', { name: 'Getting started' }).click()
    await nav.getByRole('link', { name: 'First steps' }).click()
    await expect(reader.getByRole('navigation', { name: 'Breadcrumbs' })).toContainText(
      'Getting started',
    )
    await expect(reader.getByText('Bring a waterproof notebook.')).toBeVisible()
    await nav.getByRole('link', { name: 'Packing list' }).click()
    await expect(reader.getByRole('table')).toContainText('Rain jacket')
    await nav.getByRole('link', { name: 'Route sketch' }).click()
    await expect(reader.getByText('Read-only whiteboard')).toBeVisible()
    const canvas = reader.locator('.excalidraw canvas').first()
    await expect(canvas).toBeVisible()
    await expect(reader.getByText('Private content', { exact: true })).toBeVisible()
    await expect(reader.getByText('Confidential itinerary')).toHaveCount(0)
    const oldCanvas = await canvas.elementHandle()
    const cleared = await request.put(`/api/v1/whiteboards/${board.id}/scene`, {
      data: { base_version: (await scene.json()).version, elements: [] },
    })
    expect(cleared.ok(), await cleared.text()).toBe(true)
    await reader.evaluate(() => window.dispatchEvent(new Event('focus')))
    await expect.poll(() => oldCanvas.evaluate((element) => element.isConnected)).toBe(false)
    await expect(reader.getByText('Private content', { exact: true })).toHaveCount(0)
    await expect(canvas).toBeVisible()
    await reader.setViewportSize({ width: 390, height: 844 })
    await reader.getByText('Site navigation', { exact: true }).click()
    await expect(nav.getByRole('link', { name: 'First steps' })).toBeVisible()
    const search = reader.getByRole('searchbox', { name: 'Search this site' })
    await search.fill('waterproof')
    await search.press('Enter')
    await reader.getByRole('link', { name: /First steps.*waterproof/ }).click()
    await expect(reader.getByRole('heading', { level: 1, name: 'First steps' })).toBeVisible()
    await search.fill('Confidential itinerary')
    await search.press('Enter')
    await expect(reader.getByText('No published content matches your search.')).toBeVisible()
    await search.fill('waterproof')
    await search.press('Enter')
    await expect(reader.getByRole('link', { name: /First steps.*waterproof/ })).toBeVisible()

    await page.getByRole('button', { name: 'Unpublish site' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Unpublish site' }).click()
    await expect(page.getByText('Unpublished', { exact: true })).toBeVisible()
    await reader.clock.fastForward(5 * 60_000)
    await expect(
      reader.getByRole('heading', { name: 'This site or page is unavailable.' }),
    ).toBeVisible()
    await expect(reader.getByText(/waterproof notebook/)).toHaveCount(0)
    await expect(reader).not.toHaveTitle('Field guide')
    expect((await reader.reload())?.status()).toBe(404)
    expect((await reader.goto(path))?.status()).toBe(404)
    expect(
      (
        await anonymous.request.get(`/api/v1/public/sites/${project.slug}/search?q=waterproof`)
      ).status(),
    ).toBe(404)

    const narrowed = await request.patch(api, { data: { visibility: 'private' } })
    expect(narrowed.ok(), await narrowed.text()).toBe(true)
    await page.reload()
    await expect(page.getByText('Private projects can’t be published.')).toBeVisible()
  } finally {
    await anonymous.close()
  }
})
