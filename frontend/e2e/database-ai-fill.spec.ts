import { spawn } from 'node:child_process'
import type { ChildProcess } from 'node:child_process'
import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

// A deterministic model: never a real provider.
const MODEL_PORT = Number(process.env.SYNA_E2E_API_PORT ?? 8010) + 1300
let model: ChildProcess

test.beforeAll(() => {
  model = spawn('python3', ['e2e/fake_model.py', String(MODEL_PORT)], { stdio: 'ignore' })
})

test.afterAll(() => {
  model.kill()
})

// A property a model fills in: its instructions, the rows still empty, and one row by hand.
test('a model fills a property from the rest of the row', async ({ page }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Calls', 'calls')
  await expect(async () => {
    const saved = await request.put(`/api/v1/workspaces/${workspace.id}/models/fast`, {
      data: {
        provider: 'openai_compatible',
        model: 'fake-fast',
        base_url: `http://127.0.0.1:${MODEL_PORT}/v1`,
        api_key: 'fake',
      },
    })
    expect(saved.ok()).toBe(true)
  }).toPass()
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const calls = await (
    await request.post(`/api/v1/projects/${projects[0].id}/databases`, { data: { title: 'Calls' } })
  ).json()
  const url = `/api/v1/databases/${calls.id}`
  const property = async (name: string, type: string, config = {}) => {
    await request.post(`${url}/properties`, { data: { name, type, config } })
    const found = await (await request.get(url)).json()
    return found.properties.find((prop: { name: string }) => prop.name === name).id as string
  }
  const notes = await property('Notes', 'text')
  await property('Mood', 'select', { options: [{ name: 'Good' }, { name: 'Bad' }] })
  for (const [title, text] of [
    ['Kickoff', 'It was a good start'],
    ['Review', 'A bad week'],
    ['Chat', 'Nothing special'],
  ])
    await request.post(`${url}/rows`, { data: { title, values: { [notes]: text } } })
  await page.goto(`/w/calls/p/${projects[0].slug}/pages/${calls.id}`)
  const cell = (row: number, col: number) =>
    page.locator(`[data-cell][data-row="${row}"][data-col="${col}"]`)
  await expect(cell(0, 1)).toContainText('good start')

  await page.getByRole('button', { name: 'Mood', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Fill with AI' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('What should it write?').fill('How did the call go?')
  await dialog.getByLabel('Fill the rows that are empty now').click()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-dialog.png` })
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Filling 3 rows').first()).toBeVisible()
  await expect(cell(0, 2)).toContainText('Good', { timeout: 20_000 })
  await expect(cell(1, 2)).toContainText('Bad')
  await expect(cell(2, 2)).toHaveText('')

  // On the page of the row, once it says more.
  await cell(2, 1).dblclick()
  await page.keyboard.press('ControlOrMeta+a')
  await page.keyboard.type('All good in the end')
  await page.keyboard.press('Enter')
  await expect(cell(2, 1)).toContainText('All good')
  const rows = await (await request.post(`${url}/query`, { data: {} })).json()
  const chat = rows.rows.find((row: { title: string }) => row.title === 'Chat')
  await page.goto(`/w/calls/p/${projects[0].slug}/pages/${chat.id}`)
  await page.getByRole('button', { name: 'Fill Mood with AI' }).click()
  await expect(page.getByText('Good', { exact: true })).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-row.png` })
  expect(problems).toEqual([])
})
