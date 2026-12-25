import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { createWorkspace, openLine, settingLine, signInAdmin, watchConsole } from './support'

// The keys and the guided "Connect an assistant" dialog, told in order.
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

/** Opens the line of one connected app or key. */
async function openApp(name: string) {
  const app = page.locator('[data-line^="app:"]').filter({ hasText: name })
  return openLine(page, (await app.getAttribute('data-line'))!)
}

/** Opens the dialog of a key made by hand, among the advanced lines. */
async function makeKey() {
  await page.goto('/settings/you/tokens?open=you.newKey')
  await settingLine(page, 'you.newKey').getByRole('button', { name: 'Make' }).click()
  return page.getByRole('dialog', { name: 'Make a key' })
}

test('a read-only key limited to one project is described in one sentence', async () => {
  const dialog = await makeKey()
  await dialog.getByRole('textbox', { name: 'Where you will use it' }).fill('Docs reader')
  await dialog.getByLabel('In which workspace').selectOption({ label: 'Agent Lab' })
  await dialog.getByRole('radio', { name: 'Only some' }).click()
  await dialog.getByRole('checkbox', { name: 'Atlas' }).click()

  // The dialog says it in plain words before the secret exists.
  await expect(
    dialog.getByText('It will read only in Atlas. Never more than you can do yourself.'),
  ).toBeVisible()
  await expect(
    dialog.getByText("It won't be able to write, or to read your conversations."),
  ).toBeVisible()
  await dialog.getByRole('button', { name: 'Make the key' }).click()

  const shown = page.getByRole('dialog', { name: '“Docs reader” is ready' })
  await expect(shown.getByText("you won't see it again", { exact: false })).toBeVisible()
  await expect(shown.getByRole('textbox', { name: 'The key' })).toHaveValue(/^syna_pat_/)
  await shown.getByRole('button', { name: 'Done' }).click()

  const app = await openApp('Docs reader')
  await expect(app).toContainText('Reads only in Atlas')
  await expect(app).toContainText('Never used')
  await expect(app).toContainText("It doesn't read them")
  // Saving on the fly is on the same page.
  await expect(settingLine(page, 'you.bookmarklet')).toBeVisible()
})

test('the choice about conversations says exactly what off means', async () => {
  const dialog = await makeKey()
  const conversations = dialog.getByRole('checkbox', {
    name: 'It can also read your conversations',
  })
  await expect(conversations).not.toBeChecked()
  await expect(
    dialog.getByText("It won't be able to write, or to read your conversations.", { exact: true }),
  ).toBeVisible()
  await conversations.click()
  await expect(dialog.getByText("It won't be able to write.", { exact: true })).toBeVisible()
  await dialog.getByRole('button', { name: 'Cancel' }).click()
})

test('the connect screen builds the setup with the address of the instance', async ({
  baseURL,
}) => {
  test.setTimeout(60_000)
  await page.goto(`/settings/you/tokens/connect?workspace=${slug}`)
  const dialog = page.getByRole('dialog', { name: 'Connect an assistant' })
  await dialog.getByRole('radio', { name: /^Cursor/ }).click()
  // The last step waits for a key.
  const check = dialog.getByRole('button', { name: 'Done, check it' })
  await expect(dialog.getByRole('heading', { name: 'Add it to Cursor' })).toBeVisible()
  await expect(check).toHaveCount(0)

  // It starts from the workspace the address names.
  await expect(dialog.getByText('Reads in Agent Lab, for 90 days.')).toBeVisible()
  await dialog.getByRole('button', { name: /^Change/ }).click()
  await dialog.getByRole('textbox', { name: 'Where you will use it' }).fill('Cursor laptop')
  await dialog.getByRole('radio', { name: 'Read and write' }).click()
  const made = page.waitForResponse(
    (r) => r.url().endsWith('/api/v1/auth/tokens') && r.request().method() === 'POST',
  )
  await dialog.getByRole('button', { name: 'Make the key' }).click()
  const { token: secret } = (await (await made).json()) as { token: string }
  expect(secret).toMatch(/^syna_pat_/)
  await expect(dialog.getByText('You only see it now.', { exact: false })).toBeVisible()

  // The exact setup, the real address, and the key inside the copy made right now.
  const setup = dialog.getByLabel('~/.cursor/mcp.json')
  await expect(setup).toContainText(`"url": "${baseURL}/mcp"`)
  await expect(setup).toContainText(secret)

  // A server that does not answer is said, with how to try from the assistant.
  await page.route('**/mcp', (route) => route.fulfill({ status: 502 }))
  await check.click()
  await expect(
    dialog.getByText('The browser couldn’t reach the server for assistants.', { exact: false }),
  ).toBeVisible()
  await expect(dialog.getByText("Open Cursor's settings", { exact: false })).toBeVisible()
  await page.unroute('**/mcp')
  await dialog.getByRole('button', { name: 'Close' }).click()
  await expect(dialog).toBeHidden()

  // Trying it asks the server itself which tools a key has.
  await page.goto(`/settings/you/tokens/connect?workspace=${slug}&client=other`)
  await dialog.getByRole('button', { name: 'Make the key' }).click()
  await check.click()
  await expect(dialog.getByText(/^The key works and opens \d+ tools\.$/)).toBeVisible()
  await expect(dialog.getByText('create_page')).toHaveCount(0)

  // The first real call from an assistant is noticed.
  await expect(dialog.getByText('Waiting for the first call')).toBeVisible()
  const other = await dialog.getByRole('textbox', { name: 'Authorization' }).inputValue()
  const call = await page.request.post('/mcp', {
    headers: {
      Authorization: other,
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
  await expect(dialog.getByText('Your program is connected.', { exact: false })).toBeVisible({
    timeout: 30_000,
  })
})

test('what an assistant can and can never do is said before it is approved', async () => {
  await page.goto(`/settings/you/tokens/connect#approve=${'a'.repeat(43)}.${'b'.repeat(64)}`)
  const dialog = page.getByRole('dialog', { name: 'Connect Claude Code?' })
  // In four areas, with the key each needs, never as a list of tools.
  await dialog.getByText('What an assistant can do').click()
  for (const area of ['Knowledge', 'Databases', 'Whiteboards', 'Conversations']) {
    await expect(dialog.getByRole('term').filter({ hasText: area })).toBeVisible()
  }
  await expect(dialog.getByText(/^To write: a key that reads and writes/)).toBeVisible()
  await expect(dialog.getByText('create_page')).toHaveCount(0)

  await dialog.getByText('What it can never do').click()
  await expect(
    dialog.getByText('grant access or change sharing settings.', { exact: false }),
  ).toBeVisible()
  await expect(dialog.getByText('Make other keys', { exact: false })).toBeVisible()
  await expect(dialog.getByText('ends up in the activity log', { exact: false })).toBeVisible()
  await expect(dialog.getByText('marked as untrusted', { exact: false })).toBeVisible()
  await dialog.getByRole('button', { name: 'Cancel' }).click()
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
  const app = await openApp(tokenName)
  await expect(app).toContainText('1 change')
  await app.getByRole('button', { name: 'See what it did' }).click()
  const history = settingLine(page, 'you.agentLog')
  await expect(history.getByLabel('Which assistant').locator('option:checked')).toHaveText(
    tokenName,
  )
  const written = history.getByRole('listitem').filter({ hasText: 'Agent field notes' })
  await expect(written).toHaveCount(1)
  await expect(written).toContainText('Created a page')
  await expect(written).toContainText(tokenName)
  await expect(written.getByRole('link', { name: 'Open Agent field notes' })).toHaveAttribute(
    'href',
    /\/pages\//,
  )
  await history.getByRole('link', { name: 'See everything in Activity' }).click()
  await expect(page).toHaveURL(new RegExp(`/settings/w/${slug}/activity\\?action=mcp\\.write`))
  await expect(page.getByRole('link', { name: 'Open Agent field notes' })).toBeVisible()
  await expect(page.getByText('mcp.write', { exact: true })).toHaveCount(0)
})

test('an existing key explains recovery and offers to make one instead', async () => {
  await page.goto('/settings/you/tokens/connect?client=cursor')
  const dialog = page.getByRole('dialog', { name: 'Connect an assistant' })
  await dialog.getByRole('button', { name: 'Use a key you already have' }).click()
  await dialog.getByLabel('Which key').selectOption({ label: 'Docs reader' })
  await expect(dialog.getByText('Reads only in Atlas', { exact: false })).toBeVisible()
  await expect(dialog.getByLabel('~/.cursor/mcp.json')).toContainText('Bearer your-key')
  await expect(dialog.getByText('Syna shows a key only once', { exact: false })).toBeVisible()
  // The page does not have the key, so it cannot try it: it says how to, and waits.
  await dialog.getByRole('button', { name: 'Done, check it' }).click()
  await expect(dialog.getByText('Waiting for the first call')).toBeVisible()
  await expect(dialog.getByText("Open Cursor's settings", { exact: false })).toBeVisible()
  await expect(dialog.getByText(/^The key works/)).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Make a new key' }).click()
  await expect(dialog.getByRole('button', { name: 'Make the key' })).toBeVisible()
})

test('a key is disconnected after a confirmation', async () => {
  await page.goto('/settings/you/tokens')
  const app = await openApp('Docs reader')
  await app.getByRole('button', { name: 'Disconnect' }).click()
  await page
    .getByRole('dialog', { name: 'Disconnect Docs reader?' })
    .getByRole('button', { name: 'Disconnect' })
    .click()
  await expect(page.getByText('Docs reader is disconnected.', { exact: true })).toBeVisible()
  await expect(page.locator('[data-line^="app:"]').filter({ hasText: 'Docs reader' })).toHaveCount(
    0,
  )
  await page.goto('/settings/you/tokens?open=you.disconnected')
  const gone = await openLine(page, 'you.disconnected')
  await expect(gone.getByRole('listitem').filter({ hasText: 'Docs reader' })).toContainText(
    'Disconnected just now',
  )
})
