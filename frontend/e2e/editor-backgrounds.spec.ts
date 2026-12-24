import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin } from './support'

const samples = [
  { text: 'Project overview', level: 1, color: 'red' },
  { text: 'Keep the rollout small for the first week.', level: 0, color: 'yellow' },
  { text: 'Rollout plan', level: 2, color: 'green' },
  { text: 'Daily check-in', level: 3, color: 'blue' },
] as const

test.use({ reducedMotion: 'reduce' })

test('block backgrounds stay within the text column and the handles follow the headings', async ({
  page,
}, testInfo) => {
  test.setTimeout(60_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  await signInAdmin(page.request)
  const workspace = await createWorkspace(page.request, 'Editor Layout', 'editor-layout')
  const projectResponse = await page.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: { name: 'Handbook', visibility: 'workspace', default_level_rank: 10 },
  })
  expect(projectResponse.ok()).toBe(true)
  const project = await projectResponse.json()
  const pageResponse = await page.request.post(`/api/v1/projects/${project.id}/pages`, {
    data: { title: 'Release notes' },
  })
  expect(pageResponse.ok()).toBe(true)
  const { id } = await pageResponse.json()
  await page.goto(`/w/${workspace.slug}/p/${project.slug}/pages/${id}`)

  const editor = page.locator('.bn-editor')
  const menu = page.getByRole('button', { name: 'Open block menu' })
  const blockFor = (text: string) => editor.locator('.bn-block-content', { hasText: text })
  const html =
    '<p>Working notes for the upcoming release.</p>' +
    samples
      .map(({ text, level, color }) => {
        const tag = level ? `h${level}` : 'p'
        return `<${tag} data-background-color="${color}">${text}</${tag}>`
      })
      .join('')
  await expect(editor).toHaveAttribute('contenteditable', 'true')
  await editor.locator('.bn-inline-content').first().click()
  await editor.evaluate((element, markup) => {
    const clipboardData = new DataTransfer()
    clipboardData.setData('text/html', markup)
    element.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, clipboardData }))
  }, html)
  await editor.blur()

  for (const theme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: theme })
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await page.getByRole('heading', { name: samples[0].text }).hover()
    await expect(menu).toBeVisible()
    await page.screenshot({ path: testInfo.outputPath(`${theme}.png`), animations: 'disabled' })
  }

  await expect(page.locator('article[data-wide]')).toBeVisible()
  for (const wide of [true, false]) {
    if (!wide) {
      await page.getByRole('button', { name: 'Page actions' }).click()
      await page.getByRole('menuitem', { name: /^Width/ }).press('ArrowRight')
      await page.getByRole('menuitemradio', { name: 'Narrow', exact: true }).click()
      await expect(page.locator('article[data-wide]')).toHaveCount(0)
    }

    const column = (await editor.boundingBox())!
    for (const { text, level, color } of samples) {
      const block = blockFor(text)
      const line = block.locator('.bn-inline-content')
      await expect(block).toHaveAttribute('data-background-color', color)
      await expect(block).not.toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
      await expect(block.locator('..')).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
      await expect(block).not.toHaveCSS('margin-top', '0px')
      await expect(block).not.toHaveCSS('border-top-left-radius', '0px')
      const band = (await block.boundingBox())!
      const ink = (await line.boundingBox())!
      expect(band.x).toBeGreaterThanOrEqual(column.x)
      expect(band.x + band.width).toBeLessThanOrEqual(column.x + column.width + 1)
      expect(ink.x - band.x).toBeGreaterThan(0)
      expect(ink.y - band.y).toBeGreaterThan(0)
      expect(ink.y - band.y).toBeLessThan(6)
      expect(band.y + band.height - ink.y - ink.height).toBeGreaterThan(0)

      if (level) {
        await expect(block.getByRole('heading', { level })).toHaveText(text)
        const lineHeight = await line.evaluate((element) =>
          parseFloat(getComputedStyle(element).lineHeight),
        )
        await expect
          .poll(async () => {
            // A pointer keeps moving: one move alone can be lost while the page settles.
            await line.hover()
            const handle = await menu.boundingBox()
            return handle
              ? Math.abs(handle.y + handle.height / 2 - ink.y - lineHeight / 2)
              : Infinity
          })
          .toBeLessThanOrEqual(1)
      }
    }
  }
})
