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
  const talks = await created(await request.post(`${api}/databases`, { data: { title: 'Talks' } }))
  const related = []
  for (let index = 1; index <= 7; index += 1) {
    related.push(
      await created(
        await request.post(`/api/v1/databases/${talks.id}/rows`, {
          data: {
            title: `Talk ${index}: a long presentation title about travelling in wet weather`,
          },
        }),
      ),
    )
  }
  const restrictedTalk = await created(
    await request.post(`/api/v1/databases/${talks.id}/rows`, {
      data: { title: 'Confidential talk', level_rank: 20 },
    }),
  )
  const databaseApi = `/api/v1/databases/${database.id}`
  const notes = await created(
    await request.post(`${databaseApi}/properties`, { data: { name: 'Notes', type: 'text' } }),
  )
  const category = await created(
    await request.post(`${databaseApi}/properties`, { data: { name: 'Category', type: 'text' } }),
  )
  const relation = await created(
    await request.post(`${databaseApi}/properties`, {
      data: { name: 'Talk', type: 'relation', config: { database_id: talks.id } },
    }),
  )
  const notesText = 'Choose a breathable, waterproof shell with sealed seams. '.repeat(12).trim()
  const rainJacket = await created(
    await request.post(`${databaseApi}/rows`, {
      data: {
        title: 'Rain jacket',
        values: {
          [notes.id]: notesText,
          [category.id]: 'Clothing',
          [relation.id]: [...related.map((talk) => talk.id), restrictedTalk.id],
        },
      },
    }),
  )
  const views = await request.get(`${databaseApi}/views`)
  expect(views.ok(), await views.text()).toBe(true)
  const [view] = (await views.json()) as { id: string; name: string }[]
  const resized = await request.patch(`/api/v1/database-views/${view!.id}`, {
    data: {
      config: {
        property_widths: { title: 264, [notes.id]: 420, [category.id]: 320, [relation.id]: 460 },
        property_wrap_limits: { [notes.id]: 2 },
      },
    },
  })
  expect(resized.ok(), await resized.text()).toBe(true)
  for (const [name, visible_properties] of [
    ['Mobile list', ['title', category.id, relation.id]],
    ['Properties only', [category.id, relation.id]],
  ] as const) {
    await created(
      await request.post(`${databaseApi}/views`, {
        data: { name, layout: 'list', config: { visible_properties } },
      }),
    )
  }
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

  const projectPath = `/w/${workspace.slug}/p/${project.slug}`
  await page.goto(`${projectPath}/pages/${child.id}`)
  const paragraph = page.locator('.bn-editor[contenteditable="true"] .bn-inline-content').first()
  await paragraph.click()
  await paragraph.evaluate((element) => {
    const range = document.createRange()
    range.selectNodeContents(element)
    range.collapse(false)
    const selection = window.getSelection()!
    selection.removeAllRanges()
    selection.addRange(range)
  })
  await page.keyboard.press('Enter')
  await page.keyboard.type('/linked')
  await page.getByRole('option', { name: /Linked view of a database/ }).click()
  const picker = page.getByRole('dialog')
  await picker.getByRole('button', { name: /^Packing list/ }).click()
  await picker.getByRole('button', { name: new RegExp(`^${view!.name}`) }).click()
  await expect
    .poll(async () => {
      const saved = await request.get(`/api/v1/pages/${child.id}/content`)
      return JSON.stringify((await saved.json()).content)
    })
    .toContain(view!.id)

  await page.goto(projectPath)
  await page.getByRole('main').getByRole('button', { name: 'More', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Site', exact: true }).click()
  await page.getByRole('button', { name: 'Preview audience' }).click()
  const preview = page.getByRole('dialog', { name: 'Who can read this site?' })
  await expect(preview.getByText('First steps')).toBeVisible()
  await expect(preview.getByText('Confidential itinerary')).toHaveCount(0)
  await preview.getByRole('checkbox').check()
  await preview.getByRole('button', { name: 'Publish site', exact: true }).click()
  await expect(page.getByRole('link', { name: 'Open site' })).toBeVisible()

  const anonymous = await browser.newContext({ viewport: { width: 1440, height: 900 } })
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
    const embed = reader.getByRole('region', { name: /table scroll area$/ })
    await expect(embed.getByRole('table')).toContainText('Rain jacket')
    expect(await embed.evaluate((element) => element.clientWidth)).toBeGreaterThan(960)
    expect(await embed.evaluate((element) => element.scrollWidth)).toBeGreaterThan(1400)
    await nav.getByRole('link', { name: 'Packing list' }).click()
    await expect(reader.getByRole('heading', { level: 1, name: 'Packing list' })).toBeVisible()
    await test.step('scroll the compact table with the title pinned on desktop and phone', async () => {
      const table = reader.getByRole('table')
      const scroller = reader.getByRole('region', { name: /table scroll area$/ })
      const title = table.getByRole('rowheader', { name: 'Rain jacket' })
      const end = reader.locator('[data-scroll-edge="end"]')
      const start = reader.locator('[data-scroll-edge="start"]')
      await expect(title).toBeVisible()
      const columnWidth = await title.evaluate((element) => element.getBoundingClientRect().width)
      expect(columnWidth).toBeCloseTo(264, 0)
      expect(await scroller.evaluate((element) => element.clientWidth)).toBeGreaterThan(960)
      const lightBackground = await title.evaluate(
        (element) => getComputedStyle(element).backgroundColor,
      )
      const verifyScroll = async () => {
        await expect(end).toBeVisible()
        const before = (await title.boundingBox())!.x
        await scroller.evaluate((element) => {
          element.scrollLeft = element.scrollWidth
        })
        await expect(start).toBeVisible()
        await expect(end).toHaveCount(0)
        expect(Math.abs((await title.boundingBox())!.x - before)).toBeLessThanOrEqual(1)
        await expect(table.getByText('+5', { exact: true })).toBeVisible()
        await expect(table.getByText('Private content', { exact: true })).toBeVisible()
        await expect(table.getByText('Confidential talk')).toHaveCount(0)
        const heights = await table
          .getByRole('row')
          .evaluateAll((rows) => rows.map((row) => row.getBoundingClientRect().height))
        expect(Math.max(...heights)).toBeLessThanOrEqual(64)
      }
      await verifyScroll()
      await table.getByRole('link', { name: /^Talk 1:/ }).click()
      await expect(reader.getByRole('heading', { level: 1, name: /^Talk 1:/ })).toBeVisible()
      await reader.goto(`${path}/${rainJacket.id}`)
      await expect(reader.getByText(notesText, { exact: true })).toBeVisible()
      await expect(reader.getByRole('link', { name: /^Talk 7:/ })).toBeVisible()
      await expect(reader.getByText('Confidential talk')).toHaveCount(0)
      await reader.goto(`${path}/${database.id}`)
      await reader.setViewportSize({ width: 390, height: 844 })
      await reader.getByRole('button', { name: 'Dark', exact: true }).click()
      expect(await title.evaluate((element) => getComputedStyle(element).backgroundColor)).not.toBe(
        lightBackground,
      )
      await expect.poll(() => reader.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
      await verifyScroll()
      await reader.setViewportSize({ width: 1440, height: 900 })
    })
    await test.step('show list properties and row links at phone width', async () => {
      await reader.setViewportSize({ width: 390, height: 844 })
      const views = reader.getByRole('combobox', { name: 'Database views' })
      await views.selectOption({ label: 'Mobile list' })
      const title = reader.getByRole('link', { name: 'Rain jacket', exact: true })
      const listRow = reader.getByRole('listitem').filter({ has: title })
      const property = listRow.getByText('Clothing', { exact: true })
      await expect(property).toBeVisible()
      await expect(listRow.getByRole('link', { name: /^Talk 1:/ })).toBeVisible()
      const titleBox = (await title.boundingBox())!
      expect((await property.boundingBox())!.y).toBeGreaterThanOrEqual(titleBox.y + titleBox.height)

      await views.selectOption({ label: 'Properties only' })
      const rowLink = reader.getByRole('link', { name: 'Open row' })
      await expect(reader.getByRole('listitem').filter({ has: rowLink })).toContainText('Clothing')
      await rowLink.click()
      const peek = reader.getByRole('dialog')
      await expect(peek.getByRole('heading', { name: 'Rain jacket' })).toBeVisible()
      await peek.getByRole('button', { name: 'Close' }).click()
      await reader.setViewportSize({ width: 1440, height: 900 })
    })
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
