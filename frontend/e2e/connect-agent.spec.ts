import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

// Access tokens and the guided "Connect an agent" screen, told in order.
test.describe.configure({ mode: 'serial' })

let context: BrowserContext
let page: Page
let problems: string[]
let slug: string
let projectId: string

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext()
  await signInAdmin(context.request)
  const workspace = await createWorkspace(context.request, 'Agent Lab', 'agent-lab')
  slug = workspace.slug
  for (const name of ['Atlas', 'Orbit']) {
    const created = await context.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name, default_level_rank: 10 },
    })
    expect(created.ok()).toBe(true)
    if (name === 'Atlas') projectId = (await created.json()).id
  }
  page = await context.newPage()
  problems = watchConsole(page)
})

test.afterAll(async () => {
  expect(problems).toEqual([])
  await context?.close()
})

test('a read-only token limited to one project is described in one sentence', async () => {
  await page.goto('/settings/you/tokens')
  await page.getByRole('button', { name: 'Create token' }).first().click()
  const dialog = page.getByRole('dialog', { name: 'Create an access token' })
  await dialog.getByRole('textbox', { name: 'Name' }).fill('Docs reader')
  await dialog.getByLabel('Workspace', { exact: true }).selectOption({ label: 'Agent Lab' })
  await dialog.getByRole('radio', { name: 'Only some projects' }).click()
  await dialog.getByRole('checkbox', { name: 'Atlas' }).click()
  await dialog.getByRole('button', { name: 'Review' }).click()
  const review = page.getByRole('dialog', { name: 'Review before you create' })

  // The review says it in plain words before the secret exists.
  await expect(review.getByText('Only in the project Atlas', { exact: false })).toBeVisible()
  await expect(review.getByText('Change, create or delete anything.')).toBeVisible()
  await expect(
    review.getByText('Create tokens, change membership or change security settings'),
  ).toBeVisible()
  await expect(
    review.getByText('Receive conversation text of any kind', { exact: false }),
  ).toBeVisible()
  await review.getByRole('button', { name: 'Create token' }).click()

  const shown = page.getByRole('dialog', { name: 'Your new token' })
  await expect(shown.getByText("it won't be shown again", { exact: false })).toBeVisible()
  await expect(shown.getByRole('textbox', { name: 'Access token' })).toHaveValue(/^syna_pat_/)
  await shown.getByRole('button', { name: "I've copied it" }).click()

  const row = page.getByRole('listitem').filter({ hasText: 'Docs reader' })
  await expect(row).toContainText(
    "Reads in Agent Lab, only the project Atlas. Can't change anything. No conversations.",
  )
  await expect(row).toContainText('Never used')
  await expect(page.getByRole('link', { name: 'Capture', exact: true }).last()).toHaveAttribute(
    'href',
    '/settings/you/capture',
  )
})

test('the conversations switch says exactly what off means', async () => {
  await page.getByRole('button', { name: 'Create token' }).first().click()
  const dialog = page.getByRole('dialog', { name: 'Create an access token' })
  await expect(
    dialog.getByText(
      'Off: this token never receives conversation text, including what public channels contribute to memory',
      { exact: true },
    ),
  ).toBeVisible()
  await dialog.getByRole('switch', { name: 'Include conversations' }).click()
  await expect(
    dialog.getByText('On: the token reads the conversations you read', { exact: false }),
  ).toBeVisible()
  await dialog.getByRole('button', { name: 'Cancel' }).click()
})

test('the connect screen builds the setup with the address of the instance', async ({
  baseURL,
}) => {
  test.setTimeout(60_000)
  await page.goto(`/settings/you/tokens/connect?workspace=${slug}`)
  await expect(page.getByRole('heading', { name: 'Connect an agent', level: 1 })).toBeVisible()
  // Step 2 and 3 wait for a token.
  await expect(page.getByRole('heading', { name: 'Add it to your assistant' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Check the connection' })).toHaveCount(0)

  await page.getByRole('radio', { name: 'Create a new token for this agent' }).click()
  await page.getByRole('textbox', { name: 'Name' }).fill('Claude Code laptop')
  await page.getByRole('radio', { name: 'Read and write' }).click()
  await page.getByRole('button', { name: 'Review' }).click()
  await page.getByRole('button', { name: 'Create token' }).click()

  await expect(page.getByText('“Claude Code laptop” is ready')).toBeVisible()
  const secret = await page.getByRole('textbox', { name: 'Access token' }).inputValue()
  expect(secret).toMatch(/^syna_pat_/)

  // The exact command, the real address, and the token inside the copy made right now.
  const command = page.getByLabel('Terminal')
  await expect(command).toContainText(`claude mcp add --transport http syna ${baseURL}/mcp`)
  await expect(command).toContainText(secret)

  await page.getByRole('tab', { name: 'Cursor' }).click()
  await expect(page.getByLabel('~/.cursor/mcp.json')).toContainText(`"url": "${baseURL}/mcp"`)

  // Trying it asks the server itself which tools this token has.
  await page.getByRole('button', { name: 'Check the connection' }).click()
  await expect(page.getByText(/^Connected\. This token has \d+ tools\.$/)).toBeVisible()

  await page.route('**/mcp', (route) => route.fulfill({ status: 502 }))
  await page.getByRole('button', { name: 'Check the connection' }).click()
  await expect(
    page.getByText('The browser couldn’t reach the agent server.', { exact: false }),
  ).toBeVisible()
  await expect(page.getByText("Open Cursor's settings", { exact: false })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Workspace activity log' })).toHaveAttribute(
    'href',
    `/settings/w/${slug}/activity?action=mcp.write`,
  )
  await page.unroute('**/mcp')

  // What it can do is said in four areas, with the token each needs, never as a list of tools.
  const can = page.getByRole('region', { name: 'What an agent can do' })
  for (const area of ['Knowledge', 'Databases', 'Whiteboards', 'Conversations']) {
    await expect(can.getByRole('term').filter({ hasText: area })).toBeVisible()
  }
  await expect(can.getByText(/^Writes require a read-write token/)).toBeVisible()
  await expect(page.getByText('create_page')).toHaveCount(0)

  const never = page.getByRole('region', { name: 'What an agent can never do' })
  await expect(
    never.getByText('grant access or change sharing settings.', { exact: false }),
  ).toBeVisible()
  await expect(never.getByText('recorded in the activity log', { exact: false })).toBeVisible()
  await expect(page.getByText('marked as untrusted content', { exact: false })).toBeVisible()

  // The first real call from an agent is noticed.
  await expect(page.getByText("Waiting for your agent's first call.")).toBeVisible()
  const call = await page.request.post('/mcp', {
    headers: {
      Authorization: `Bearer ${secret}`,
      Accept: 'application/json, text/event-stream',
      'Content-Type': 'application/json',
    },
    data: {
      jsonrpc: '2.0',
      id: 1,
      method: 'tools/call',
      params: { name: 'list_workspaces', arguments: {} },
    },
  })
  expect(call.ok()).toBe(true)
  // The server writes the count every 15 seconds and the page asks for it every 4.
  await expect(page.getByText('Your agent just reached Syna.')).toBeVisible({ timeout: 30_000 })
})

test('the personal and workspace logs identify a write and link to its target', async () => {
  const tokenName = 'Cursor audit token'
  const token = await context.request.post('/api/v1/auth/tokens', {
    data: { name: tokenName, read_only: false },
  })
  expect(token.status()).toBe(201)
  const { token: secret } = await token.json()
  const write = await page.request.post('/mcp', {
    headers: {
      Authorization: `Bearer ${secret}`,
      Accept: 'application/json, text/event-stream',
      'Content-Type': 'application/json',
      'User-Agent': 'Cursor test client',
    },
    data: {
      jsonrpc: '2.0',
      id: 1,
      method: 'tools/call',
      params: {
        name: 'create_page',
        arguments: { project_id: projectId, title: 'Agent field notes' },
      },
    },
  })
  expect(write.ok()).toBe(true)
  expect(await write.text()).toContain('Agent field notes')

  await page.goto('/settings/you/tokens')
  const row = page
    .getByRole('listitem')
    .filter({ has: page.getByRole('button', { name: tokenName, exact: true }) })
  await expect(row).toContainText('1 write')
  await row.getByRole('button', { name: tokenName, exact: true }).click()
  await expect(row.getByRole('link', { name: 'Open Agent field notes' })).toHaveAttribute(
    'href',
    /\/pages\//,
  )
  const history = page.getByRole('region', { name: 'What my agents did' })
  await expect(history.getByText(`Created a page “Agent field notes” · ${tokenName}`)).toBeVisible()
  await history.getByRole('link', { name: 'Workspace activity log' }).click()
  await expect(page.getByRole('combobox', { name: 'What happened' })).toHaveValue('mcp.write')
  await expect(page.getByRole('link', { name: 'Open Agent field notes' })).toBeVisible()
  await expect(page.getByText('mcp.write', { exact: true })).toHaveCount(0)
})

test('an existing token explains recovery and offers to create one instead', async () => {
  await page.goto('/settings/you/tokens/connect')
  await page.getByRole('radio', { name: 'Use a token I already have' }).click()
  await page.getByLabel('Token', { exact: true }).selectOption({ label: 'Docs reader' })
  await expect(
    page.getByText('Reads in Agent Lab, only the project Atlas', { exact: false }),
  ).toBeVisible()
  await expect(page.getByLabel('Terminal')).toContainText('Bearer YOUR_SYNA_TOKEN')
  await expect(page.getByRole('button', { name: 'Check the connection' })).toHaveCount(0)
  await expect(page.getByText('Run claude mcp list', { exact: false })).toBeVisible()
  await expect(page.getByText('Use the value you saved', { exact: false })).toBeVisible()
  await page.getByRole('button', { name: 'Create a new token instead' }).click()
  await expect(page.getByRole('textbox', { name: 'Name' })).toBeVisible()
})

test('a token is revoked after a confirmation', async () => {
  const activity = await context.request.get('/api/v1/mcp/activity')
  expect(activity.ok()).toBe(true)
  const { revoked_tokens } = await activity.json()
  await page.goto('/settings/you/tokens')
  await page.getByRole('button', { name: 'Docs reader', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Latest writes' })).toBeVisible()
  await page.getByRole('button', { name: 'Revoke Docs reader' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Revoke token' }).click()
  await expect(page.getByRole('button', { name: 'Docs reader', exact: true })).toHaveCount(0)
  await page
    .getByRole('button', { name: `${revoked_tokens.length + 1} revoked`, exact: true })
    .click()
  await expect(page.getByText('Docs reader', { exact: true })).toBeVisible()
})
