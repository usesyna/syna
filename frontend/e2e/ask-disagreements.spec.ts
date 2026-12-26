import { expect, test } from '@playwright/test'
import type { APIRequestContext, Page } from '@playwright/test'
import { startFakeModel } from './fakeModel'
import type { FakeModel } from './fakeModel'

// Must match e2e/stack.py.
const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
const WORKSPACE = 'disagreements'
const FIVE = 'The late delivery penalty of Alfa Logistica is 5 percent.'
const THREE = 'The late delivery penalty of Alfa Logistica is 3 percent.'

test.describe.configure({ mode: 'serial', timeout: 120_000 })

let fake: FakeModel
let page: Page
let conversation = ''

async function created(request: APIRequestContext, path: string, data: object) {
  const response = await request.post(`/api/v1${path}`, { data })
  expect(response.ok(), await response.text()).toBe(true)
  return ((await response.json()) as { id: string }).id
}

test.beforeAll(async ({ browser }) => {
  fake = await startFakeModel()
  fake.delayMs = 0
  page = await browser.newPage()
  const request = page.request
  await request.post('/api/v1/auth/setup', { data: { setup_token: SETUP_TOKEN, ...ada } })
  const workspace = await created(request, '/workspaces', {
    name: 'Disagreements',
    slug: WORKSPACE,
  })
  const project = await created(request, `/workspaces/${workspace}/projects`, {
    name: 'Suppliers',
    default_level_rank: 10,
  })
  const notes: string[] = []
  for (const [title, body] of [
    ['Contract with Alfa', `The contract lasts two years. ${FIVE}`],
    ['Mail from Alfa', `Hello Ada. ${THREE} Talk soon.`],
  ]) {
    notes.push(
      await created(request, '/memory/items', { kind: 'note', project_id: project, title, body }),
    )
  }
  for (const [slot, model] of [
    ['chat', 'fake-chat'],
    ['fast', 'fake-fast'],
  ]) {
    const put = await request.put(`/api/v1/workspaces/${workspace}/models/${slot}`, {
      data: {
        provider: 'openai_compatible',
        model,
        base_url: fake.url,
        api_key: 'sk-fake',
        tools: slot === 'chat',
      },
    })
    expect(put.ok()).toBe(true)
  }
  fake.agent = {
    calls: notes.map((id) => ({ name: 'get_memory_item', arguments: { id } })),
    answer:
      'The contract sets the penalty at 5 percent [1], while Alfa wrote 3 percent [2].\n\n[DISAGREE 1 2]',
  }
})

test.afterAll(async () => {
  await page.close()
  await fake.close()
})

test('an answer shows two sources that disagree, and leads to the decision', async () => {
  await page.goto(`/w/${WORKSPACE}/ask?workspace=${WORKSPACE}`)
  await page
    .getByRole('textbox', { name: 'Your question' })
    .fill('What is the late delivery penalty of Alfa?')
  await page.keyboard.press('Enter')

  const box = page.getByRole('region', { name: 'Two sources say different things' })
  await expect(box).toBeVisible({ timeout: 60_000 })
  await expect(box.getByRole('listitem').nth(0)).toContainText(FIVE)
  await expect(box.getByRole('listitem').nth(1)).toContainText(THREE)
  await expect(page.getByText(/\[DISAGREE/)).toHaveCount(0)
  await expect(page).toHaveURL(/\/ask\/[0-9a-f-]{36}/)
  conversation = page.url()

  await box.getByRole('link', { name: 'Decide which one is right' }).click()
  await expect(
    page.getByRole('heading', { name: 'Two sources say different things' }),
  ).toBeVisible()
  await page.getByRole('button', { name: 'One applies from a date' }).click()
  await page.getByRole('radio', { name: /Source 2/ }).check()
  await page.getByLabel('Applies from').fill('2026-03-01')
  await page.getByRole('button', { name: /Save decision/ }).click()
  await expect(page.getByRole('heading', { name: "You're all caught up" })).toBeVisible()
})

test('the answer says what was decided since, and the decision can be undone', async () => {
  await page.goto(conversation)
  const box = page.getByRole('region', { name: 'Two sources say different things' })
  await expect(box).toContainText('source 2 applies from')

  await box.getByRole('link', { name: 'See the decision' }).click()
  await page.getByRole('button', { name: 'Undo the decision' }).click()
  await expect(page.getByRole('button', { name: 'One applies from a date' })).toBeVisible()
})
