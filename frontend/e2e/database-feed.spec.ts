import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

// A feed of rows with their text, and the layouts of the page of a row.
test('a feed shows the text of the rows and a row page lays out its properties', async ({
  page,
}) => {
  const problems = watchConsole(page)
  await page.setViewportSize({ width: 1600, height: 900 })
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Feed', 'feed')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const news = await (
    await request.post(`/api/v1/projects/${projects[0].id}/databases`, { data: { title: 'News' } })
  ).json()
  const url = `/api/v1/databases/${news.id}`
  const property = async (name: string) => {
    const made = await request.post(`${url}/properties`, { data: { name, type: 'text' } })
    expect(made.ok()).toBe(true)
    return (await made.json()).id as string
  }
  const city = await property('City')
  const author = await property('Author')
  await request.patch(`${url}/properties/${city}`, { data: { on_page: 'highlight' } })
  const row = await (
    await request.post(`${url}/rows`, {
      data: { title: 'Opening', values: { [city]: 'Rome', [author]: 'Ada' } },
    })
  ).json()
  const view = await (
    await request.post(`${url}/views`, { data: { name: 'Feed', layout: 'feed' } })
  ).json()
  const at = (id: string) => `/w/feed/p/${projects[0].slug}/pages/${id}`

  await page.goto(at(row.id))
  const editor = page.locator('.syna-editor [contenteditable="true"]').first()
  await editor.click()
  await page.keyboard.type('The doors open on Monday.')
  await expect(page.getByRole('region', { name: 'Highlighted properties' })).toContainText('Rome')
  const properties = page.getByRole('region', { name: 'Properties', exact: true })
  await expect(properties).toContainText('Ada')
  await expect(properties).not.toContainText('Rome')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-stacked.png` })

  await request.patch(url, { data: { page_layout: 'panel' } })
  await page.reload()
  const panel = page.getByRole('complementary', { name: 'Properties' })
  await expect(panel).toContainText('Ada')
  await expect(editor).toContainText('The doors open')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-panel.png` })
  await panel.getByRole('button', { name: 'Hide properties' }).click()
  await expect(panel).toHaveCount(0)
  await page.getByRole('button', { name: 'Show properties' }).click()
  await expect(panel).toBeVisible()

  await request.patch(url, { data: { page_layout: 'tabs' } })
  await page.reload()
  await expect(editor).toContainText('The doors open')
  await expect(properties).toHaveCount(0)
  await page.getByRole('radio', { name: 'Properties' }).click()
  await expect(properties).toContainText('Ada')
  await expect(editor).toBeHidden()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-tabs.png` })
  await page.getByRole('radio', { name: 'Text' }).click()
  await expect(editor).toBeVisible()

  await page.goto(`${at(news.id)}?v=${view.id}`)
  const entry = page.getByRole('article', { name: 'Opening' })
  await expect(entry).toContainText('The doors open on Monday.')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-feed.png` })
  await entry.getByRole('button', { name: 'Opening' }).click()
  await expect(page.getByRole('region', { name: 'Highlighted properties' })).toBeVisible()
  expect(problems).toEqual([])
})
