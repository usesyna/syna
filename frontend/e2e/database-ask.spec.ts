import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'
import { startFakeModel } from './fakeModel'
import type { FakeModel } from './fakeModel'
import { createWorkspace, signInAdmin, watchConsole } from './support'

// A deterministic model: never a real provider.
let fake: FakeModel

test.beforeAll(async () => {
  fake = await startFakeModel()
})

test.afterAll(async () => {
  await fake?.close()
})

const shot = async (page: Page, name: string) => {
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-${name}.png` })
}

// Beside its table, a database is asked in plain words: the answer shows rows in the table,
// then proposes a change of several rows, written once confirmed and taken back after.
test('a database is asked beside its table', async ({ page }) => {
  test.setTimeout(120_000)
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Supply', 'supply')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const suppliers = await (
    await request.post(`/api/v1/projects/${projects[0].id}/databases`, {
      data: { title: 'Suppliers' },
    })
  ).json()
  const url = `/api/v1/databases/${suppliers.id}`
  await request.post(`${url}/properties`, {
    data: {
      name: 'State',
      type: 'select',
      config: { options: [{ name: 'Late' }, { name: 'On time' }] },
    },
  })
  await request.post(`${url}/properties`, { data: { name: 'City', type: 'text' } })
  const { properties } = await (await request.get(url)).json()
  const state = properties.find((prop: { name: string }) => prop.name === 'State')
  const city = properties.find((prop: { name: string }) => prop.name === 'City')
  const option = (name: string) =>
    state.config.options.find((item: { name: string }) => item.name === name).id as string
  const rows: string[] = []
  for (const [title, value, place] of [
    ['Rossi Metalli', 'Late', 'Torino'],
    ['Bianchi Legno', 'On time', 'Milano'],
    ['Verdi Carta', 'Late', 'Milano'],
  ] as const) {
    const row = await request.post(`${url}/rows`, {
      data: { title, values: { [state.id]: option(value), [city.id]: place } },
    })
    rows.push((await row.json()).id)
  }

  const address = `/w/supply/p/${projects[0].slug}/pages/${suppliers.id}`
  await page.goto(address)
  await expect(page.getByRole('grid').getByText('Rossi Metalli')).toBeVisible()
  // Without a model there is nothing to ask.
  await expect(page.getByRole('button', { name: 'Ask', exact: true })).toHaveCount(0)

  for (const slot of ['chat', 'fast'])
    expect(
      (
        await request.put(`/api/v1/workspaces/${workspace.id}/models/${slot}`, {
          data: {
            provider: 'openai_compatible',
            model: `fake-${slot}`,
            base_url: fake.url,
            api_key: 'sk-fake',
            tools: slot === 'chat',
          },
        })
      ).ok(),
    ).toBe(true)
  await page.reload()
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  const panel = page.getByRole('complementary', { name: 'Ask this database' })
  const question = panel.getByRole('textbox', { name: 'Question' })
  await expect(question).toBeFocused()
  await shot(page, 'empty')

  fake.agent = {
    calls: [
      {
        name: 'show_rows',
        arguments: { filter: { property: 'State', operator: 'equals', value: 'Late' } },
      },
    ],
    answer: 'Two suppliers are late: Rossi Metalli [1] and Verdi Carta [2].',
  }
  await question.fill('Which suppliers are late?')
  await question.press('Enter')
  await expect(panel.getByText('Two suppliers are late')).toBeVisible({ timeout: 30_000 })
  const table = page.getByRole('grid')
  await expect(table.getByText('Bianchi Legno')).toHaveCount(0)
  await expect(table.getByText('Verdi Carta')).toBeVisible()
  await shot(page, 'shown')
  // It was never saved: taken back, every row is there, and the answer shows them again.
  await page.getByRole('button', { name: 'Reset' }).click()
  await expect(table.getByText('Bianchi Legno')).toBeVisible()
  await panel.getByRole('button', { name: 'Show in the table' }).click()
  await expect(table.getByText('Bianchi Legno')).toHaveCount(0)

  // Asked about a filter nobody saved: the answer brings it back with its own order.
  fake.agent = {
    calls: [{ name: 'show_rows', arguments: { sorts: [{ property: 'City' }] } }],
    answer: 'Sorted by city.',
  }
  await question.fill('Sort them by city')
  // The answer before is saved: until then Enter asks nothing.
  await expect(panel.getByRole('button', { name: 'Send' })).toBeEnabled({ timeout: 30_000 })
  await question.press('Enter')
  await expect(panel.getByText('Sorted by city.')).toBeVisible({ timeout: 30_000 })
  await page.getByRole('button', { name: 'Reset' }).click()
  await expect(table.getByText('Bianchi Legno')).toBeVisible()
  await panel.getByRole('button', { name: 'Show in the table' }).last().click()
  await expect(table.getByText('Verdi Carta')).toBeVisible()
  await expect(table.getByText('Bianchi Legno')).toHaveCount(0)

  fake.agent = {
    calls: [
      {
        name: 'update_rows',
        arguments: {
          rows: [rows[0], rows[2]].map((row_id) => ({ row_id, values: { State: 'On time' } })),
        },
      },
    ],
    answer: 'I proposed to mark both as on time.',
  }
  await question.fill('Mark them as on time')
  await expect(panel.getByRole('button', { name: 'Send' })).toBeEnabled({ timeout: 30_000 })
  await question.press('Enter')
  const card = panel.getByRole('group', { name: /Edit rows in/ })
  await expect(card).toBeVisible({ timeout: 30_000 })
  await expect(card.getByRole('button', { name: /Confirm/ })).toBeEnabled({ timeout: 30_000 })
  await card.getByRole('button', { name: /Preview/ }).click()
  await expect(card).toContainText('Verdi Carta')
  await shot(page, 'proposed')
  await card.getByRole('button', { name: /Confirm/ }).click()
  await expect(table.getByText('Verdi Carta')).toHaveCount(0, { timeout: 20_000 })
  await card.getByRole('button', { name: 'Undo' }).click()
  await expect(card).toContainText('Undone')
  await expect(table.getByText('Verdi Carta')).toBeVisible({ timeout: 20_000 })

  if (process.env.SHOT) {
    await page.emulateMedia({ colorScheme: 'dark' })
    await shot(page, 'dark')
    await page.setViewportSize({ width: 360, height: 740 })
    await page.waitForTimeout(500)
    await shot(page, 'phone')
  }
  fake.agent = null
  expect(problems).toEqual([])
})
