import { expect, test } from '@playwright/test'
import type { APIRequestContext, APIResponse, Page } from '@playwright/test'
import { startFakeModel } from './fakeModel'
import type { FakeModel } from './fakeModel'
import { addMember, createWorkspace, signedIn, signInAdmin, watchConsole } from './support'

/*
 * An agent of a workspace from the first example to its log: set up in Settings, allowed to
 * write in one project, started by hand, its change undone; then asked in a channel, and
 * stopped for the whole server. The model is the fake of the suite.
 */

const kate = { name: 'Kate Bell', email: 'kate@example.com', password: 'telephone-lines' }
const SPACE = 'agents-e2e'
const AGENTS = `/settings/w/${SPACE}/agents`

test.describe.configure({ mode: 'serial' })

let page: Page
let fake: FakeModel
let workspace: { id: string }
let project: { id: string }
let plan: { id: string }
let problems: string[]

async function json<T>(request: Promise<APIResponse>): Promise<T> {
  const response = await request
  expect(response.ok(), await response.text()).toBe(true)
  return response.json() as Promise<T>
}

const writes = (title: string) => [
  { name: 'get_page', arguments: { id: plan.id } },
  {
    name: 'create_page',
    arguments: {
      project_id: project.id,
      title,
      markdown: 'The launch moved to the ninth of January [1].',
    },
  },
]

/** Set SYNA_E2E_SHOTS to a folder to keep a picture of each screen. */
async function shot(name: string, target: Page = page) {
  const folder = process.env.SYNA_E2E_SHOTS
  if (folder) await target.screenshot({ path: `${folder}/${name}.png`, fullPage: true })
}

test.beforeAll(async ({ browser }) => {
  fake = await startFakeModel()
  const context = await browser.newContext()
  const request: APIRequestContext = context.request
  await signInAdmin(request)
  workspace = await createWorkspace(request, 'Harbour', SPACE)
  await addMember(request, browser, workspace.id, kate)
  project = (
    await json<{ id: string }[]>(request.get(`/api/v1/workspaces/${workspace.id}/projects`))
  )[0]!
  plan = await json<{ id: string }>(
    request.post(`/api/v1/projects/${project.id}/pages`, {
      data: { title: 'Launch plan', level_rank: 0 },
    }),
  )
  page = await context.newPage()
  problems = watchConsole(page)
})

test.afterAll(async () => {
  await page.context().close()
  await fake.close()
})

test('without a model the page says why there are no agents', async () => {
  await page.goto(AGENTS)
  await expect(page.getByText(/Agents need a language model/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'New agent' })).toHaveCount(0)
  await shot('no-model')
})

test('an agent starts from an example, off, and writes only once allowed', async () => {
  for (const [slot, model] of [
    ['chat', 'fake-chat'],
    ['fast', 'fake-fast'],
  ]) {
    await json(
      page.request.put(`/api/v1/workspaces/${workspace.id}/models/${slot}`, {
        data: {
          provider: 'openai_compatible',
          model,
          base_url: fake.url,
          api_key: 'sk-fake',
          tools: slot === 'chat',
        },
      }),
    )
  }
  await page.reload()
  await expect(page.getByRole('button', { name: 'New agent' })).toBeVisible()
  await shot('list-empty')
  await page.getByRole('button', { name: 'Use Weekly summary' }).click()
  const dialog = page.getByRole('dialog', { name: 'New agent' })
  await shot('new')
  await dialog.getByRole('button', { name: 'Create' }).click()
  await expect(page.getByRole('heading', { level: 1, name: /Weekly summary/ })).toBeVisible()
  await expect(page.getByRole('switch', { name: 'Off' })).not.toBeChecked()
  await expect(page.getByRole('button', { name: 'Start now' })).toBeDisabled()

  await page.getByRole('button', { name: /^Writes by itself/ }).click()
  await page.getByRole('checkbox', { name: 'General' }).check()
  await shot('writes')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('button', { name: /^Writes by itself\s*General/ })).toBeVisible()

  // Answering in channels brings the reading of channels with it.
  await page.getByRole('switch', { name: 'People can start it with @' }).click()
  await expect(page.getByRole('switch', { name: 'People can start it with @' })).toBeChecked()
  await expect(page.getByRole('button', { name: /^What it uses.*reads channels/ })).toBeVisible()

  await page.getByRole('switch', { name: 'Off' }).click()
  await expect(page.getByRole('switch', { name: 'On' })).toBeChecked()
})

test('a run tells what it read and changed, and the change can be undone', async () => {
  fake.agent = { calls: writes('Week 52'), answer: 'I wrote the summary: the launch moved [1].' }
  fake.data = { follows_instructions: true, unverified: ['The ninth of January is not there.'] }
  await page.getByRole('button', { name: 'Start now' }).click()
  const run = page.getByRole('button', { name: /Done, 1 change/ })
  await expect(run).toBeVisible({ timeout: 25_000 })
  await expect(page.getByText('$0.0064 of $5.00 this month')).toBeVisible()
  await run.click()
  await expect(page.getByText('Started by Ada Lovelace')).toBeVisible()
  await expect(page.getByText('The ninth of January is not there.')).toBeVisible()
  await expect(page.getByRole('link', { name: '[1]' })).toHaveAttribute('href', `/pages/${plan.id}`)
  await shot('agent')
  await page.emulateMedia({ colorScheme: 'dark' })
  await shot('agent-dark')
  await page.setViewportSize({ width: 360, height: 780 })
  await shot('agent-phone-dark')
  await page.emulateMedia({ colorScheme: 'light' })
  await shot('agent-phone')
  const width = await page.evaluate(() => document.documentElement.scrollWidth)
  expect(width).toBeLessThanOrEqual(360)
  await page.goto(AGENTS)
  await expect(page.getByRole('link', { name: /Weekly summary/ })).toBeVisible()
  await shot('list-phone')
  await page.setViewportSize({ width: 1280, height: 800 })
  await shot('list')
  await page.getByRole('link', { name: /Weekly summary/ }).click()
  await page.getByRole('button', { name: /Done, 1 change/ }).click()

  await page.getByRole('list', { name: 'Changes' }).getByRole('link', { name: 'Week 52' }).click()
  await expect(page.getByText('The launch moved to the ninth of January')).toBeVisible()
  await shot('page')
  await page.goBack()
  await page.getByRole('button', { name: /Done, 1 change/ }).click()
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(page.getByText(/^Created a page\. Undone/)).toBeVisible()
})

test('people ask it in a channel and see that an agent answers', async ({ browser }) => {
  const { agents } = await json<{ agents: { bot_id: string }[] }>(
    page.request.get(`/api/v1/workspaces/${workspace.id}/agents`),
  )
  const channel = await json<{ id: string }>(
    page.request.post(`/api/v1/projects/${project.id}/channels`, { data: { name: 'launch' } }),
  )
  const added = await page.request.put(
    `/api/v1/conversations/${channel.id}/bots/${agents[0]!.bot_id}`,
  )
  expect(added.ok(), await added.text()).toBe(true)
  fake.agent = {
    calls: [{ name: 'get_page', arguments: { id: plan.id } }],
    answer: 'The launch is in the plan [1].',
  }
  fake.data = { follows_instructions: true, unverified: [] }

  const context = await signedIn(browser, kate)
  await json(context.request.post(`/api/v1/conversations/${channel.id}/join`))
  const kates = await context.newPage()
  await kates.goto(`/messages/${channel.id}`)
  const composer = kates.getByRole('textbox', { name: /^Message #launch/ })
  await composer.click()
  await kates.keyboard.type('@Week')
  const option = kates.getByRole('option', { name: /Weekly summary/ })
  await expect(option).toBeVisible()
  await expect(kates.getByRole('option')).toHaveCount(1)
  await shot('mention', kates)
  await kates.keyboard.press('Enter')
  await kates.keyboard.type('when is the launch?')
  await kates.keyboard.press('Enter')
  // It answers in the thread of the message.
  await kates.getByRole('button', { name: /1 reply/ }).click({ timeout: 20_000 })
  await expect(kates.getByText(/The launch is in the plan/)).toBeVisible({ timeout: 25_000 })
  await expect(kates.getByTitle(/An agent of the workspace/).first()).toBeVisible()
  await shot('channel', kates)

  // Who only reads sees the agent and its log, with nothing to change.
  await kates.goto(AGENTS)
  await kates.getByRole('link', { name: /Weekly summary/ }).click()
  await expect(kates.getByText('What it did')).toBeVisible()
  await expect(kates.getByRole('switch')).toHaveCount(0)
  // The run by hand and the answer: both read a page this person reads too.
  await expect(kates.getByRole('button', { name: /Done/ })).toHaveCount(2)
  await shot('member', kates)
  await context.close()
})

test('somebody who is not an admin has agents of their own, which an admin stops', async ({
  browser,
}) => {
  const members = await json<{ user_id: string; email: string }[]>(
    page.request.get(`/api/v1/workspaces/${workspace.id}/members`),
  )
  const who = members.find((person) => person.email === kate.email)!
  await json(
    page.request.patch(`/api/v1/workspaces/${workspace.id}/members/${who.user_id}`, {
      data: { role: 'editor' },
    }),
  )
  await json(
    page.request.patch(`/api/v1/workspaces/${workspace.id}/settings`, {
      data: { create_agents: 'editors' },
    }),
  )
  const context = await signedIn(browser, kate)
  const kates = await context.newPage()
  await kates.goto(AGENTS)
  await expect(kates.getByText(/your agents have spent \$0\.00 of the \$5\.00/)).toBeVisible()
  await shot('c-list-member', kates)
  await kates.getByRole('button', { name: 'Use Late tasks' }).click()
  await kates.getByRole('dialog').getByRole('button', { name: 'Create' }).click()
  await expect(kates.getByRole('heading', { level: 1, name: /Late tasks/ })).toBeVisible()
  await kates.getByRole('switch', { name: 'Off' }).click()
  await expect(kates.getByRole('switch', { name: 'On' })).toBeChecked()

  await page.goto(AGENTS)
  await page.getByRole('button', { name: /^Monthly limit for each/ }).click()
  await expect(page.getByText(/share this amount/)).toBeVisible()
  await page.waitForTimeout(300)
  await shot('c-list-admin')
  await page.setViewportSize({ width: 390, height: 844 })
  await page.emulateMedia({ colorScheme: 'dark' })
  await shot('c-list-admin-phone-dark')
  await page.emulateMedia({ colorScheme: 'light' })
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.getByRole('link', { name: /Late tasks/ }).click()
  await page.getByRole('switch', { name: 'On' }).click()
  await expect(page.getByText(/Stopped by somebody who looks after agents/)).toBeVisible()

  await kates.reload()
  await expect(kates.getByText(/Stopped by somebody who looks after agents/)).toBeVisible()
  await kates.getByRole('switch', { name: 'Off' }).click()
  await expect(kates.getByText(/Ask an admin to turn it on again/).first()).toBeVisible()
  await shot('c-stopped-member', kates)
  await context.close()
})

test('the switch of the server stops every agent', async () => {
  await page.goto('/settings/server/agents')
  await page.getByRole('switch', { name: 'Agents of the workspaces' }).click()
  const dialog = page.getByRole('dialog', { name: 'Turn all the agents off?' })
  await dialog.getByRole('button', { name: 'Turn off' }).click()
  await expect(dialog).toBeHidden()
  await shot('server')
  await page.goto(AGENTS)
  await expect(page.getByText(/Agents are turned off on this server/)).toBeVisible()
  expect(problems).toEqual([])
})
