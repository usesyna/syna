import { setTimeout as delay } from 'node:timers/promises'
import { expect, test } from '@playwright/test'
import type { APIRequestContext, Locator, Page, Request } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

async function create<T>(request: APIRequestContext, path: string, data: object): Promise<T> {
  const response = await request.post(`/api/v1/${path}`, { data })
  expect(response.ok(), await response.text()).toBe(true)
  return response.json()
}

function tableRow(container: Page | Locator, id: string) {
  return container.locator(`[data-database-row-id="${id}"]`)
}

async function openFromTable(row: Locator) {
  await row.locator('[data-col="0"]').hover()
  await row.getByRole('button', { name: 'Open', exact: true }).click()
}

async function setMode(container: Page | Locator, page: Page, mode: string) {
  await container.getByRole('button', { name: 'View settings' }).click()
  const choice = page.getByText(mode, { exact: true })
  const radio = page.getByRole('radio', { name: mode, exact: true })
  if (await radio.isChecked()) {
    await page.keyboard.press('Escape')
    await expect(choice).toBeHidden()
    return
  }
  const saved = page.waitForResponse(
    (response) =>
      response.request().method() === 'PATCH' && response.url().includes('/database-views/'),
  )
  await choice.click()
  expect((await saved).ok()).toBe(true)
  await expect(choice).toBeHidden()
}

async function setupEmbed(page: Page, slug = 'inline-row-previews', withReferences = false) {
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Inline row previews', slug)
  const project = await create<{ id: string; slug: string }>(
    request,
    `workspaces/${workspace.id}/projects`,
    { name: 'Launch', visibility: 'workspace', default_level_rank: 10, fact_review_mode: 'auto' },
  )
  const pages = `/w/${workspace.slug}/p/${project.slug}/pages`
  const host = await create<{ id: string }>(request, `projects/${project.id}/pages`, {
    kind: 'doc',
    title: 'Launch plan',
  })
  if (withReferences) {
    await create(request, `projects/${project.id}/pages`, { kind: 'doc', title: 'Team handbook' })
  }
  const hostUrl = `${pages}/${host.id}`
  await page.goto(hostUrl)
  const editor = page.locator('.bn-editor[contenteditable="true"]')
  await editor.locator('.bn-inline-content').first().click()
  await page.keyboard.insertText('Launch tasks and notes')
  if (withReferences) {
    await page.keyboard.type(' @handbook', { delay: 40 })
    await expect(page.getByRole('option', { name: /Team handbook/ })).toBeVisible()
    await page.keyboard.press('Enter')
    await expect(editor.getByRole('link', { name: 'Team handbook' })).toBeVisible()
    await page.keyboard.press('Enter')
    await page.keyboard.type('/callout')
    await expect(page.getByRole('option', { name: /Callout/ })).toBeVisible()
    await page.keyboard.press('Enter')
    await page.keyboard.insertText('Ship on Friday.')
    const intro = editor.locator('.bn-inline-content').first()
    await intro.click()
    await intro.evaluate((element) => {
      const range = document.createRange()
      range.selectNodeContents(element)
      range.collapse(false)
      const selection = window.getSelection()!
      selection.removeAllRanges()
      selection.addRange(range)
    })
  }
  await page.keyboard.press('Enter')
  await page.keyboard.type('/database')
  await page.getByRole('option', { name: /Database – inline/ }).click()
  const embed = editor.locator('[data-content-type="databaseView"]')
  await expect(embed.getByRole('tab', { name: 'Table' })).toBeVisible()
  const databaseId = (await embed.getAttribute('data-database-id'))!
  const effort = await create<{ id: string }>(request, `databases/${databaseId}/properties`, {
    name: 'Effort',
    type: 'number',
  })
  const stage = await create<{ id: string; config: { options: { id: string }[] } }>(
    request,
    `databases/${databaseId}/properties`,
    { name: 'Stage', type: 'select', config: { options: [{ name: 'Planned' }] } },
  )
  await create(request, `databases/${databaseId}/views`, {
    name: 'Board',
    layout: 'board',
    config: { group_by: stage.id },
  })
  const first = await create<{ id: string }>(request, `databases/${databaseId}/rows`, {
    title: 'First task',
    values: { [effort.id]: 3, [stage.id]: stage.config.options[0]!.id },
  })
  const second = await create<{ id: string }>(request, `databases/${databaseId}/rows`, {
    title: 'Second task',
    values: { [stage.id]: stage.config.options[0]!.id },
  })
  await page.reload()
  await expect(tableRow(embed, first.id)).toBeVisible()
  return {
    editor,
    embed,
    first,
    second,
    host,
    hostUrl,
    databaseUrl: `${pages}/${databaseId}`,
    pages,
  }
}

for (const mode of ['Side panel', 'Center'] as const) {
  test(`opening an inline row in ${mode.toLowerCase()} keeps the host editor mounted`, async ({
    page,
  }) => {
    test.setTimeout(60_000)
    await page.setViewportSize({ width: 1440, height: 800 })
    const { editor, embed, first, hostUrl } = await setupEmbed(
      page,
      mode === 'Center' ? 'inline-row-host-center' : 'inline-row-host-side',
      true,
    )
    await expect(editor.locator('[data-content-type="callout"]')).toContainText('Ship on Friday.')
    await expect(editor.getByRole('link', { name: 'Team handbook' })).toBeVisible()
    // The blocks on both sides of the database used to invalidate the whole range.
    expect(
      await editor
        .locator('[data-content-type]')
        .evaluateAll((blocks) => blocks.map((block) => block.getAttribute('data-content-type'))),
    ).toEqual(['paragraph', 'databaseView', 'callout'])
    await setMode(embed, page, mode)
    const row = tableRow(embed, first.id)
    await row.locator('[data-col="0"]').hover()
    const observation = await editor.evaluateHandle((host) => {
      const selector = '.bn-block-outer'
      const originalBlocks = [...host.querySelectorAll(selector)]
      let blockMutations = 0
      const observer = new MutationObserver((records) => {
        for (const record of records) {
          if (record.target !== host && !host.contains(record.target)) continue
          for (const node of [...record.addedNodes, ...record.removedNodes]) {
            if (node instanceof Element) {
              blockMutations +=
                Number(node.matches(selector)) + node.querySelectorAll(selector).length
            }
          }
        }
      })
      observer.observe(document.body, { childList: true, subtree: true })
      return {
        sample: () => ({
          blockMutations,
          originalBlocksMounted: originalBlocks.every((block) => block.isConnected),
        }),
        stop: () => observer.disconnect(),
      }
    })

    let rowPageReads = 0
    let supportReads = 0
    const count = (request: Request) => {
      if (request.method() !== 'GET') return
      const { pathname } = new URL(request.url())
      if (pathname === `/api/v1/pages/${first.id}`) rowPageReads++
      if (/^\/api\/v1\/(auth\/me|workspaces\/[^/]+\/(projects|members))$/.test(pathname)) {
        supportReads++
      }
    }
    page.on('request', count)
    try {
      await row.getByRole('button', { name: 'Open', exact: true }).click()
      // Sample the entire interval even if the preview never settles enough to show a title.
      await delay(5000)
      const mutations = await observation.evaluate((sample) => sample.sample())
      expect.soft(mutations, 'host block mutations in five seconds').toEqual({
        blockMutations: 0,
        originalBlocksMounted: true,
      })
      expect.soft(rowPageReads, 'row page reads in five seconds').toBeLessThan(4)
      expect.soft(supportReads, 'session, project and member reads in five seconds').toBeLessThan(6)
      await expect(page).toHaveURL(hostUrl)
      const surface = page.getByRole(mode === 'Center' ? 'dialog' : 'complementary', {
        name: 'Open row',
      })
      await expect(surface).toBeVisible()
      await expect(surface.getByRole('textbox', { name: 'Title' })).toHaveValue('First task')
      await expect(surface.locator('.bn-editor[contenteditable="true"]')).toBeVisible()
    } finally {
      page.off('request', count)
      await observation.evaluate((sample) => sample.stop())
      await observation.dispose()
    }
  })
}

test('opens and edits centered rows from an inline table and board', async ({ page }) => {
  test.setTimeout(60_000)
  const problems = watchConsole(page)
  await page.setViewportSize({ width: 1440, height: 800 })
  const { embed, first, second, host, hostUrl, databaseUrl, pages } = await setupEmbed(page)
  await setMode(embed, page, 'Center')

  const standalone = await page.context().newPage()
  const standaloneProblems = watchConsole(standalone)
  await standalone.goto(databaseUrl)
  await openFromTable(tableRow(standalone, first.id))
  const control = standalone.getByRole('dialog', { name: 'Open row' })
  await expect(control.getByRole('textbox', { name: 'Title' })).toHaveValue('First task')
  await expect(control.locator('.bn-editor[contenteditable="true"]')).toBeVisible()
  expect(standaloneProblems).toEqual([])
  await standalone.close()

  const firstRow = tableRow(embed, first.id)
  const dialog = page.getByRole('dialog', { name: 'Open row' })
  const title = dialog.getByRole('textbox', { name: 'Title' })
  const body = dialog.locator('.bn-editor[contenteditable="true"]')
  let releaseRow!: () => void
  const rowReady = new Promise<void>((resolve) => (releaseRow = resolve))
  await page.route(
    `**/api/v1/database-rows/${first.id}`,
    async (route) => {
      await rowReady
      await route.continue()
    },
    { times: 1 },
  )
  try {
    await openFromTable(firstRow)
    await expect(dialog.locator('[aria-busy="true"]')).toBeVisible()
  } finally {
    releaseRow()
  }
  await expect(title).toHaveValue('First task')
  await expect(body).toBeVisible()
  await expect(page).toHaveURL(hostUrl)

  async function expectCentered() {
    expect(await dialog.evaluate((element) => element.parentElement === document.body)).toBe(true)
    const bounds = (await dialog.boundingBox())!
    const viewport = page.viewportSize()!
    expect(bounds.x + bounds.width / 2).toBeCloseTo(viewport.width / 2, 0)
    expect(bounds.y + bounds.height / 2).toBeCloseTo(viewport.height / 2, 0)
    const veil = await page.locator('body > .veil').boundingBox()
    expect(veil).toEqual({ x: 0, y: 0, ...viewport })
  }
  await expectCentered()
  await expect
    .poll(() => dialog.evaluate((element) => element.contains(document.activeElement)))
    .toBe(true)
  // Even a programmatic focus attempt on the background is returned to the modal.
  await embed.locator('[data-database-grid]').focus()
  await expect
    .poll(() => dialog.evaluate((element) => element.contains(document.activeElement)))
    .toBe(true)

  await dialog.getByRole('button', { name: /^Effort/ }).click()
  const effort = dialog.getByRole('textbox', { name: 'Effort' })
  await effort.fill('42')
  await effort.press('Enter')
  await expect(dialog.getByRole('button', { name: /^Effort/ })).toHaveText('42')

  await body.locator('.bn-inline-content').first().click()
  for (let index = 1; index <= 24; index++) {
    await page.keyboard.insertText(`Row notes ${index}`)
    if (index < 24) await page.keyboard.press('Enter')
  }
  await expect(body).toContainText('Row notes 24')
  await expect(dialog.getByText('Saved', { exact: true })).toBeVisible()
  await expect(dialog.getByRole('button', { name: 'Close', exact: true })).toBeInViewport()
  const scroller = dialog.locator('.overflow-y-auto').first()
  await scroller.evaluate((element) => (element.scrollTop = 0))
  await scroller.hover()
  await page.mouse.wheel(0, 400)
  await expect.poll(() => scroller.evaluate((element) => element.scrollTop)).toBeGreaterThan(0)
  await page.keyboard.press('Escape')
  await expect(dialog).toBeVisible()
  await page.keyboard.press('ArrowDown')
  await expect(title).toHaveValue('Second task')
  await dialog.getByRole('button', { name: 'Previous row' }).click()
  await expect(title).toHaveValue('First task')
  await expect(body).toContainText('Row notes 24')
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await expect(firstRow).toContainText('42')
  await expect(page.locator('main .bn-editor')).toContainText('Launch tasks and notes')
  await expect(page.locator('main .bn-editor')).not.toContainText('Row notes')
  await expect(embed.getByRole('grid')).toBeFocused()

  await page.keyboard.press('Shift+Enter')
  await expect(title).toHaveValue('First task')
  await dialog.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(dialog).toBeHidden()

  const narrowed = await page.request.patch(`/api/v1/pages/${host.id}`, {
    data: { full_width: false },
  })
  expect(narrowed.ok()).toBe(true)
  await page.reload()
  await expect(embed.getByRole('tab', { name: 'Table' })).toBeVisible()
  await expect(page.locator('article[data-wide]')).toHaveCount(0)
  await openFromTable(firstRow)
  await expect(body).toContainText('Row notes 24')
  await expectCentered()
  await dialog.getByRole('button', { name: 'Close', exact: true }).click()

  await embed.getByRole('tab', { name: 'Board', exact: true }).click()
  const card = embed.locator(`[data-card-id="${second.id}"]`)
  await expect(card).toBeVisible()
  await setMode(embed, page, 'Center')
  await card.click()
  await expect(title).toHaveValue('Second task')
  await expect(body).toBeVisible()
  await expectCentered()
  await dialog.getByRole('button', { name: 'Open as page' }).click()
  await expect(page).toHaveURL(`${pages}/${second.id}`)
  await page.goBack()
  await expect(page).toHaveURL(hostUrl)
  await expect(card).toBeVisible()
  await expect(dialog).toBeHidden()

  await page.setViewportSize({ width: 390, height: 844 })
  await card.click()
  await expect(page).toHaveURL(`${pages}/${second.id}`)
  await expect(page.locator('.bn-editor[contenteditable="true"]')).toBeVisible()
  await expect(dialog).toBeHidden()
  await page.goBack()
  await expect(card).toBeVisible()

  await page.setViewportSize({ width: 1440, height: 800 })
  await embed.getByRole('tab', { name: 'Table', exact: true }).click()
  await setMode(embed, page, 'Side panel')
  await openFromTable(firstRow)
  const side = page.getByRole('complementary', { name: 'Open row' })
  await expect(side.locator('.bn-editor[contenteditable="true"]')).toContainText('Row notes 24')
  await page.keyboard.press('Escape')
  await expect(side).toBeHidden()
  await setMode(embed, page, 'Full page')
  await openFromTable(firstRow)
  await expect(page).toHaveURL(`${pages}/${first.id}`)
  await expect(page.locator('.bn-editor[contenteditable="true"]')).toContainText('Row notes 24')
  await page.goBack()
  await expect(firstRow).toContainText('42')
  expect(problems).toEqual([])
})

for (const layout of ['Table', 'Board'] as const) {
  test(`opening inline ${layout.toLowerCase()} rows keeps requests bounded in every mode`, async ({
    page,
  }) => {
    test.setTimeout(60_000)
    await page.setViewportSize({ width: 1440, height: 800 })
    const { embed, first, hostUrl, pages } = await setupEmbed(
      page,
      `inline-row-requests-${layout.toLowerCase()}`,
    )
    const row =
      layout === 'Table' ? tableRow(embed, first.id) : embed.locator(`[data-card-id="${first.id}"]`)
    if (layout === 'Board') await embed.getByRole('tab', { name: layout, exact: true }).click()

    for (const mode of ['Center', 'Side panel', 'Full page'] as const) {
      await test.step(mode, async () => {
        await setMode(embed, page, mode)
        await expect(row).toBeVisible()
        await expect(embed.locator('[aria-busy="true"]')).toHaveCount(0)
        const view = await embed.evaluateHandle((block) => {
          const section = block.querySelector('[data-embed="database"] > section')!
          const busySelector = '[aria-busy="true"]'
          let busy = false
          const observer = new MutationObserver((records) => {
            busy ||= records.some((record) => {
              if (record.type === 'attributes') {
                return (
                  record.oldValue === 'true' || (record.target as Element).matches(busySelector)
                )
              }
              return [...record.addedNodes].some(
                (node) =>
                  node instanceof Element &&
                  (node.matches(busySelector) || node.querySelector(busySelector)),
              )
            })
          })
          observer.observe(block, {
            subtree: true,
            childList: true,
            attributeFilter: ['aria-busy'],
            attributeOldValue: true,
          })
          return {
            finish: () => {
              observer.disconnect()
              return { busy, mounted: section.isConnected }
            },
          }
        })

        let pageReads = 0
        let rowQueries = 0
        const count = (request: Request) => {
          const { pathname } = new URL(request.url())
          if (request.method() === 'GET' && /^\/api\/v1\/pages\/[^/]+$/.test(pathname)) pageReads++
          if (
            request.method() === 'POST' &&
            /^\/api\/v1\/databases\/[^/]+\/query$/.test(pathname)
          ) {
            rowQueries++
          }
        }
        page.on('request', count)
        const fullPage = mode === 'Full page'
        const surface =
          mode === 'Center'
            ? page.getByRole('dialog', { name: 'Open row' })
            : mode === 'Side panel'
              ? page.getByRole('complementary', { name: 'Open row' })
              : page.getByRole('main')
        try {
          if (layout === 'Table') await openFromTable(row)
          else await row.click()
          const quietWindow = delay(5000)
          await expect(page).toHaveURL(fullPage ? `${pages}/${first.id}` : hostUrl)
          await expect(surface.getByRole('textbox', { name: 'Title', exact: true })).toHaveValue(
            'First task',
          )
          await quietWindow
          expect(pageReads, 'page detail requests in five seconds').toBeLessThan(4)
          expect(rowQueries, 'database row queries in five seconds').toBeLessThan(4)
          expect(await view.evaluate((observation) => observation.finish())).toEqual({
            busy: false,
            mounted: !fullPage,
          })
        } finally {
          page.off('request', count)
          await view.dispose()
        }
        if (fullPage) {
          await page.goBack()
          await expect(row).toBeVisible()
        } else {
          await surface.getByRole('button', { name: 'Close', exact: true }).click()
          await expect(surface).toBeHidden()
        }
      })
    }
  })
}
