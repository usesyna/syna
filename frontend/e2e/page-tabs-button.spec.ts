import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

test('a page keeps its blocks in tabs, and a button adds a row', async ({ page }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Tabs', 'tabs')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const project = projects[0]
  const made = await request.post(`/api/v1/projects/${project.id}/databases`, {
    data: { title: 'Tasks' },
  })
  const database = await made.json()
  const template = await request.post(`/api/v1/databases/${database.id}/templates`, {
    data: { name: 'Weekly', title: 'Weekly review', body: 'Agenda of the week' },
  })
  expect(template.ok()).toBe(true)
  const doc = await (
    await request.post(`/api/v1/projects/${project.id}/pages`, { data: { title: 'Launch' } })
  ).json()
  await page.goto(`/w/tabs/p/${project.slug}/pages/${doc.id}`)
  const editor = page.locator('.syna-editor [contenteditable="true"]').first()
  await editor.click()
  await page.keyboard.type('/tabs')
  await page.getByRole('option', { name: /^Tabs/ }).click()
  const tab = (name: string) => editor.getByRole('tab', { name, exact: true })
  await expect(tab('Tab 1')).toHaveAttribute('aria-selected', 'true')

  // An empty line, Backspace and Shift+Tab keep the text in its tab.
  await page.keyboard.type('First')
  await page.keyboard.press('Enter')
  await page.keyboard.press('Enter')
  await page.keyboard.type('Second')
  await page.keyboard.press('Shift+Tab')
  await page.keyboard.press('Home')
  await page.keyboard.press('Backspace')
  await page.keyboard.press('Backspace')
  await page.keyboard.type(' and ')
  await expect(editor.getByText('First and Second')).toBeVisible()
  await page.keyboard.press('Home')
  await page.keyboard.press('Backspace')

  await tab('Tab 2').click()
  await expect(editor.getByText('First and Second')).toBeHidden()
  await editor.locator('.node-tab + .bn-block-group .bn-inline-content:visible').click()
  await page.keyboard.type('In the other')
  await tab('Tab 1').click()
  await expect(editor.getByText('First and Second')).toBeVisible()
  await expect(editor.getByText('In the other')).toBeHidden()

  await editor.getByRole('button', { name: 'Add a tab' }).click()
  await page.getByLabel('Name of the tab').fill('Costs')
  await page.keyboard.press('Enter')
  await expect(tab('Costs')).toHaveAttribute('aria-selected', 'true')
  await editor.getByRole('button', { name: 'Options of Costs' }).click()
  await page.getByRole('menuitem', { name: 'Move left' }).click()
  await expect(editor.getByRole('tab')).toHaveText(['Tab 1', 'Costs', 'Tab 2'])

  // A button after the tabs.
  await page.locator('.bn-block-group').first().locator('> .bn-block-outer').last().click()
  // The tabs were selected as a whole: the editor takes the click before the first key.
  await page.waitForTimeout(200)
  await page.keyboard.type('/button')
  await page.getByRole('option', { name: /^Button/ }).click()
  await page.getByLabel('Text', { exact: true }).fill('New task')
  await page.getByLabel('When pressed').selectOption('row')
  await page.getByLabel('Database', { exact: true }).selectOption(database.id)
  await page.getByLabel('Template', { exact: true }).selectOption('Weekly')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-button.png` })
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()
  await page.reload()
  await expect(editor.getByRole('tab')).toHaveText(['Tab 1', 'Costs', 'Tab 2'])
  await expect(editor.getByText('First and Second')).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-tabs.png` })
  await editor.getByRole('button', { name: 'New task', exact: true }).click()
  await expect(page).not.toHaveURL(new RegExp(doc.id))
  await expect(page.getByText('Agenda of the week')).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Title' })).toHaveValue('Weekly review')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-templated.png` })
  expect(problems).toEqual([])
})
