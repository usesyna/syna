import { execFileSync, spawn } from 'node:child_process'
import type { ChildProcess } from 'node:child_process'
import { expect, test } from '@playwright/test'
import type { APIRequestContext, Browser, BrowserContext, Page } from '@playwright/test'

// Must match e2e/stack.py.
const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
const bob = { name: 'Bob Rule', email: 'bob.rules@example.com', password: 'rules-and-blocks' }
const WORKSPACE = 'automation-lab'
const DATABASE = process.env.SYNA_E2E_DATABASE ?? 'syna_e2e'
// A deterministic model for the rules: never a real provider. Not API + 1000: that is the
// fake identity provider of the single sign-on tests (playwright.config.ts).
const MODEL_PORT = Number(
  process.env.SYNA_E2E_MODEL_PORT ?? Number(process.env.SYNA_E2E_API_PORT ?? 8020) + 2000,
)

test.describe.configure({ mode: 'serial' })

let context: BrowserContext
let page: Page
let model: ChildProcess
const ids: Record<string, string> = {}

function backend(script: string, args: string[] = []): string {
  return execFileSync(
    'uv',
    ['run', '--directory', '../backend', 'python', `../frontend/e2e/${script}`, ...args],
    {
      env: { ...process.env, SYNA_E2E_DATABASE: DATABASE, SYNA_LLM_ALLOWED_HOSTS: '127.0.0.1' },
      encoding: 'utf8',
    },
  )
}

/** What a worker would do now: run the rules and page jobs that are waiting. */
function runJobs() {
  backend('run_jobs.py')
}

async function json<T = Record<string, string>>(
  response: Awaited<ReturnType<APIRequestContext['get']>>,
) {
  expect(response.ok(), await response.text()).toBe(true)
  return (await response.json()) as T
}

async function signIn(request: APIRequestContext) {
  const setup = await request.post('/api/v1/auth/setup', {
    data: { setup_token: SETUP_TOKEN, name: ada.name, email: ada.email, password: ada.password },
  })
  if (!setup.ok()) {
    const login = await request.post('/api/v1/auth/login', {
      data: { email: ada.email, password: ada.password },
    })
    expect(login.ok()).toBe(true)
  }
}

async function newContext(browser: Browser): Promise<[BrowserContext, Page]> {
  const other = await browser.newContext()
  return [other, await other.newPage()]
}

async function signInAsBob(browser: Browser): Promise<[BrowserContext, Page]> {
  const [other, otherPage] = await newContext(browser)
  const login = await other.request.post('/api/v1/auth/login', {
    data: { email: bob.email, password: bob.password },
  })
  expect(login.ok()).toBe(true)
  return [other, otherPage]
}

test.beforeAll(async ({ browser }) => {
  model = spawn('python3', ['e2e/fake_model.py', String(MODEL_PORT)], { stdio: 'ignore' })
  context = await browser.newContext()
  page = await context.newPage()
  const request = context.request
  await signIn(request)
  const workspace = await json(
    await request.post('/api/v1/workspaces', { data: { name: 'Automation Lab', slug: WORKSPACE } }),
  )
  ids.workspace = workspace.id!
  const atlas = await json(
    await request.post(`/api/v1/workspaces/${ids.workspace}/projects`, {
      data: { name: 'Atlas', default_level_rank: 10, fact_review_mode: 'auto' },
    }),
  )
  ids.atlas = atlas.id!
  const borealis = await json(
    await request.post(`/api/v1/workspaces/${ids.workspace}/projects`, {
      data: { name: 'Borealis', default_level_rank: 10 },
    }),
  )
  ids.borealis = borealis.id!
  const projects = await json<{ id: string; is_default: boolean }[]>(
    await request.get(`/api/v1/workspaces/${ids.workspace}/projects`),
  )
  ids.general = projects.find((project) => project.is_default)!.id
  backend('seed_memory.py', [ids.atlas])
})

test.afterAll(async () => {
  await context?.close()
  model?.kill()
})

async function setUpModel() {
  await json(
    await context.request.put(`/api/v1/workspaces/${ids.workspace}/models/fast`, {
      data: {
        provider: 'openai_compatible',
        model: 'fake-fast',
        base_url: `http://127.0.0.1:${MODEL_PORT}/v1`,
        api_key: 'sk-fake',
      },
    }),
  )
}

function ruleRow(name: string) {
  return page.getByRole('listitem').filter({ has: page.getByRole('link', { name, exact: true }) })
}

test('the default rules are listed, waiting for a model, with the way to set one up', async () => {
  await page.goto(`/w/${WORKSPACE}`)
  // Open the workspace's tools from its group in All projects.
  await page
    .getByRole('complementary', { name: 'Workspace' })
    .getByRole('link', { name: 'All projects' })
    .click()
  await page.getByRole('table').getByRole('button', { name: 'Only Automation Lab' }).click()
  await page
    .getByRole('navigation', { name: 'Sections of all projects' })
    .getByRole('link', { name: 'Automations' })
    .click()
  await expect(page.getByRole('heading', { name: 'Automations', level: 2 })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Default rules' })).toBeVisible()
  for (const name of [
    'Summarise long items',
    'Extract facts from imported items',
    'Classify by type',
    'Weekly digest per project',
  ]) {
    await expect(ruleRow(name)).toBeVisible()
  }
  await expect(ruleRow('Summarise long items')).toContainText(
    "When an item is added or changes and it doesn't come from Conversations, summarise it if it is longer than 1,500 characters.",
  )
  await expect(ruleRow('Classify by type')).toContainText('Waiting for a model')
  // The missing model is said once, for the page; each rule only shows its status.
  await expect(ruleRow('Classify by type')).not.toContainText('It needs a model')
  await expect(page.getByRole('link', { name: 'Set up a model' })).toHaveCount(1)
  // The digest writes pages: it ships turned off and needs no model.
  await expect(ruleRow('Weekly digest per project')).toContainText('Off')
  await expect(page.getByRole('heading', { name: 'No rules of your own yet' })).toBeVisible()
})

/** The server's answer to turning a rule on or off. */
function ruleSaved(enabled: boolean) {
  return page.waitForResponse(
    async (response) =>
      /\/automation-rules\/[0-9a-f-]+$/.test(response.url()) &&
      response.request().method() === 'PATCH' &&
      response.ok() &&
      ((await response.json()) as { enabled: boolean }).enabled === enabled,
  )
}

test('turning a rule off and on responds at once, and can be undone', async () => {
  const toggle = page.getByRole('switch', { name: 'Run “Summarise long items”' })
  await expect(toggle).toBeChecked()
  await toggle.click()
  await expect(toggle).not.toBeChecked()
  await expect(page.getByText('“Summarise long items” is off', { exact: true })).toBeVisible()
  const undone = ruleSaved(true)
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(toggle).toBeChecked()
  await undone

  // The switch answers at once; the reload waits for the server to have it.
  const off = ruleSaved(false)
  await toggle.click()
  await expect(toggle).not.toBeChecked()
  await off
  await page.reload()
  await expect(page.getByRole('switch', { name: 'Run “Summarise long items”' })).not.toBeChecked()
  await page.getByRole('switch', { name: 'Run “Summarise long items”' }).click()
  await expect(page.getByRole('switch', { name: 'Run “Summarise long items”' })).toBeChecked()
})

test('a default rule, once edited, says so and can be restored', async () => {
  await setUpModel()
  await page.reload()
  await expect(ruleRow('Classify by type')).not.toContainText('Waiting for a model')
  await page.getByRole('button', { name: 'More for “Classify by type”' }).click()
  await page.getByRole('menuitem', { name: 'Edit' }).click()
  await expect(page.getByRole('heading', { name: 'Classify by type', level: 1 })).toBeVisible()
  await page.getByRole('textbox', { name: 'Name' }).fill('Classify incoming items')
  await page.getByRole('button', { name: 'Save changes' }).click()

  await expect(
    page.getByRole('heading', { name: /Classify incoming items/, level: 1 }),
  ).toBeVisible()
  await expect(page.getByText('Default, edited')).toBeVisible()
  await page.getByRole('button', { name: 'Restore default' }).click()
  await expect(page.getByRole('dialog')).toContainText('go back to how Syna ships them')
  await page.getByRole('button', { name: 'Restore', exact: true }).click()
  await expect(page.getByRole('heading', { name: /Classify by type/, level: 1 })).toBeVisible()
  await expect(page.getByText('Default', { exact: true })).toBeVisible()
})

test('a labelling rule written as a sentence, tested, saved and seen at work', async () => {
  await page.goto(`/w/${WORKSPACE}/automations`)
  await page.getByRole('banner').getByRole('link', { name: 'New rule' }).click()
  await expect(page.getByRole('heading', { name: 'New rule', level: 1 })).toBeVisible()

  const sentence = page.getByRole('region', { name: 'What it does' })
  await expect(sentence).toContainText(
    'When an item is added or changes, label it as the labels you choose.',
  )
  await page.getByRole('button', { name: /^Then:/ }).click()
  const labels = page.getByRole('textbox', { name: 'Labels to choose from' })
  await labels.fill('security')
  await labels.press('Enter')
  await labels.fill('billing')
  await labels.press('Enter')
  await page.keyboard.press('Escape')
  await expect(sentence).toContainText('label it as security or billing.')

  // Only items in Atlas: a typed condition, said in the sentence.
  await page.getByRole('button', { name: /^Only if:/ }).click()
  await page.getByRole('button', { name: 'Add a condition' }).click()
  await page.getByRole('menuitem', { name: 'In these projects' }).click()
  await page.getByRole('checkbox', { name: 'Atlas' }).check()
  await page.keyboard.press('Escape')
  await expect(sentence).toContainText('and it is in Atlas, label it as security or billing.')

  await page.getByRole('textbox', { name: 'Name' }).fill('Security or billing')

  // Try it before saving: nothing is written.
  const test = page.getByRole('region', { name: 'Try it' })
  await expect(test.getByText('Most recent item it would act on')).toBeVisible()
  await test.getByRole('button', { name: 'Run the test' }).click()
  await expect(test.getByText('It would add these labels')).toBeVisible()
  await expect(test.getByRole('list', { name: 'Labels it would add' })).toContainText('security')
  // Examples while writing the conditions, and no temporary copy of the rule anywhere.
  await expect(page.getByText(/of the latest items would match/)).toBeVisible()
  const listed = await json<{ name: string }[]>(
    await context.request.get(`/api/v1/workspaces/${ids.workspace}/automation-rules`),
  )
  expect(listed.some((rule) => rule.name.startsWith('Test of'))).toBe(false)

  await page.getByRole('button', { name: 'Create rule' }).click()
  await expect(page.getByRole('heading', { name: 'Security or billing', level: 1 })).toBeVisible()
  await expect(page.getByText('Runs as', { exact: true })).toBeVisible()
  await expect(page.getByText('No runs you can see yet.')).toBeVisible()

  // A note about billing arrives; the rule labels it.
  const note = await json(
    await context.request.post('/api/v1/memory/items', {
      data: {
        kind: 'note',
        project_id: ids.atlas,
        title: 'Billing export fails',
        body: 'The billing export fails every Monday since the upgrade.',
      },
    }),
  )
  runJobs()
  await page.reload()
  const runs = page.getByRole('list', { name: 'Run history' })
  await expect(runs).toContainText('Done')
  await expect(runs).toContainText('Read 1 · wrote 1')
  await expect(runs).toContainText('after a change in memory')
  ids.labelRule = page.url().split('/').pop()!

  await page.goto(`/w/${WORKSPACE}/memories/${note.id}`)
  const tags = page.getByRole('list', { name: 'Labels' })
  await expect(tags).toContainText('billing')
})

test('the run history comes a page at a time, with older runs on request', async () => {
  const rule = ids.labelRule
  const first = await json<{ items: Record<string, unknown>[] }>(
    await context.request.get(`/api/v1/automation-rules/${rule}/runs`),
  )
  const run = first.items[0]!
  // The stack has too few runs to fill a page: the API's answer is cut in two.
  const runsUrl = (url: URL) => url.pathname === `/api/v1/automation-rules/${rule}/runs`
  await page.route(runsUrl, (route) => {
    const cursor = new URL(route.request().url()).searchParams.get('cursor')
    return route.fulfill({
      json: cursor
        ? { items: [{ ...run, id: crypto.randomUUID() }], next_cursor: null }
        : { items: [run], next_cursor: 'older' },
    })
  })
  await page.goto(`/w/${WORKSPACE}/automations/${rule}`)
  const runs = page.getByRole('list', { name: 'Run history' })
  await expect(runs.getByRole('listitem')).toHaveCount(1)
  await page.getByRole('button', { name: 'Show older runs' }).click()
  await expect(runs.getByRole('listitem')).toHaveCount(2)
  await expect(page.getByRole('button', { name: 'Show older runs' })).toBeHidden()

  // The outcome is asked of the server, so every page of the history is of that kind.
  const filtered = page.waitForRequest((request) => request.url().includes('outcome=failed'))
  await page.getByRole('radio', { name: 'Failed' }).click()
  await filtered
  await page.unroute(runsUrl)
})

test('a paused rule says why, and an admin takes it over', async ({ browser }) => {
  // Bob, an editor, writes a rule for Borealis, then becomes a viewer.
  const invite = await json(
    await context.request.post(`/api/v1/workspaces/${ids.workspace}/invites`, {
      data: { email: bob.email, role: 'editor', clearance_rank: 10 },
    }),
  )
  const token = invite.link!.split('/invite/')[1]!
  const [bobContext] = await newContext(browser)
  const accepted = await bobContext.request.post(`/api/v1/auth/invites/${token}/accept`, {
    data: { name: bob.name, password: bob.password },
  })
  expect(accepted.ok(), await accepted.text()).toBe(true)
  const rule = await json(
    await bobContext.request.post(`/api/v1/workspaces/${ids.workspace}/automation-rules`, {
      data: {
        name: 'Borealis questions',
        project_id: ids.borealis,
        trigger: { type: 'manual' },
        action: { type: 'classify', labels: ['question'] },
      },
    }),
  )
  await bobContext.close()
  const members = await json<{ user_id: string; email: string }[]>(
    await context.request.get(`/api/v1/workspaces/${ids.workspace}/members`),
  )
  ids.bob = members.find((member) => member.email === bob.email)!.user_id
  await json(
    await context.request.patch(`/api/v1/workspaces/${ids.workspace}/members/${ids.bob}`, {
      data: { role: 'viewer' },
    }),
  )

  await page.goto(`/w/${WORKSPACE}/automations/${rule.id}`)
  await page.getByRole('button', { name: 'Run now' }).click()
  await expect(
    page.getByText('Run queued: it starts in a few seconds', { exact: true }),
  ).toBeVisible()
  runJobs()
  await page.reload()
  await expect(page.getByText('Paused', { exact: true })).toBeVisible()
  const note = page.getByRole('note')
  await expect(note).toContainText('It runs as someone who can no longer reach what it needs.')
  await note.getByRole('button', { name: 'Take ownership' }).click()
  await expect(page.getByText('The rule now runs as you', { exact: true })).toBeVisible()
  await expect(page.getByRole('note')).toHaveCount(0)
  await expect(page.getByText('On', { exact: true })).toBeVisible()
})

test('an editor of one project cannot change the rules of the whole workspace', async ({
  browser,
}) => {
  await json(
    await context.request.post(`/api/v1/projects/${ids.atlas}/members`, {
      data: { user_id: ids.bob, role: 'editor' },
    }),
  )
  const [bobContext, bobPage] = await signInAsBob(browser)
  await bobPage.goto(`/w/${WORKSPACE}/automations`)
  await expect(bobPage.getByRole('link', { name: 'New rule' })).toBeVisible()
  const row = bobPage
    .getByRole('listitem')
    .filter({ has: bobPage.getByRole('link', { name: 'Classify by type', exact: true }) })
  await expect(row).toBeVisible()
  await expect(row.getByRole('switch')).toHaveCount(0)
  await expect(row.getByRole('button', { name: /More for/ })).toHaveCount(0)

  await row.getByRole('link', { name: 'Classify by type' }).click()
  await expect(bobPage.getByRole('heading', { name: 'Classify by type', level: 1 })).toBeVisible()
  await expect(bobPage.getByRole('link', { name: 'Edit' })).toHaveCount(0)
  await bobPage.goto(bobPage.url() + '/edit')
  await expect(
    bobPage.getByRole('heading', { name: "You can't change this rule" }).first(),
  ).toBeVisible()
  await expect(bobPage.getByText('Only admins change workspace-wide rules.')).toBeVisible()

  // A rule of their own project is theirs to write.
  await bobPage.goto(`/w/${WORKSPACE}/automations/new`)
  await expect(bobPage.getByRole('combobox', { name: 'Applies to' })).toHaveValue(ids.atlas!)
  await bobContext.close()
})

test('a living block fills itself, live for everyone, and becomes text when detached', async ({
  browser,
}) => {
  const created = await json(
    await context.request.post(`/api/v1/projects/${ids.general}/pages`, {
      data: { title: 'Weekly status', kind: 'doc' },
    }),
  )
  const url = `/w/${WORKSPACE}/p/general/pages/${created.id}`
  await page.goto(url)
  const editor = page.locator('.syna-editor [contenteditable="true"]')
  await editor.click()
  await page.keyboard.type('/living')
  await expect(page.getByRole('option', { name: 'Living block' })).toBeVisible()
  await page.keyboard.press('Enter')

  const dialog = page.getByRole('dialog', { name: 'Add a living block' })
  await expect(dialog).toContainText('It uses only sources every reader of this page can open')
  await dialog.getByRole('textbox', { name: 'What should it answer?' }).fill('signing keys')
  await dialog.getByRole('radio', { name: 'Only when asked' }).click()
  await dialog.getByRole('button', { name: 'Add block' }).click()

  const block = page.locator('.syna-living')
  await expect(block).toHaveAccessibleName('Living block')
  await expect(block).toContainText('signing keys')
  // The first answer may already be there.
  await expect(block).toContainText(/Writing the first answer…|Updated/)

  // A viewer opens the page in another browser: same block, no controls.
  const [bobContext, bobPage] = await signInAsBob(browser)
  await bobPage.goto(url)
  const bobBlock = bobPage.locator('.syna-living')
  await expect(bobBlock).toContainText('signing keys')
  await expect(bobBlock.getByRole('button', { name: 'Refresh now' })).toHaveCount(0)

  runJobs()
  const bobEditor = bobPage.locator('.bn-editor')
  await expect(page.locator('.bn-editor')).toContainText('Signing keys rotate every 90 days')
  await expect(bobEditor).toContainText('Signing keys rotate every 90 days')
  await expect(block).toContainText(/Updated .* · \d+ sources?/)

  // People don't type into it: their keystrokes are refused, and the block says why.
  // At the start of the line, not on its citation chip, which opens the source.
  await page
    .locator('.syna-editor .bn-inline-content')
    .filter({ hasText: 'Signing keys rotate every 90 days' })
    .first()
    .click({ position: { x: 4, y: 8 } })
  await page.keyboard.type('zz')
  await expect(page.locator('.bn-editor')).not.toContainText('zz')

  await block.getByRole('button', { name: 'Refresh now' }).click()
  runJobs()
  await expect(page.locator('.bn-editor')).toContainText('Signing keys rotate every 90 days')

  // A shape fixed from its menu: the same statements as to-dos, for everyone, not to be ticked.
  await block.hover()
  await block.getByRole('button', { name: 'Shape: Automatic' }).click()
  await page.getByRole('menuitemradio', { name: 'To-dos' }).click()
  await expect(block.getByRole('button', { name: 'Shape: To-dos' })).toBeAttached()
  runJobs()
  const todo = page
    .locator('[data-content-type="checkListItem"]')
    .filter({ hasText: 'Signing keys' })
  await expect(todo.first()).toBeVisible()
  await expect(bobPage.locator('[data-content-type="checkListItem"]').first()).toBeVisible()
  await expect(bobBlock.getByRole('button', { name: /^Shape/ })).toHaveCount(0)
  await todo.first().getByRole('checkbox').click({ force: true })
  await expect(todo.first().getByRole('checkbox')).not.toBeChecked()

  await block.hover()
  await block.getByRole('button', { name: 'More for this block' }).click()
  await page.getByRole('menuitem', { name: 'Turn into ordinary text' }).click()
  await page.getByRole('button', { name: 'Turn into text' }).click()
  await expect(page.getByText('The block is now ordinary text', { exact: true })).toBeVisible()
  await expect(page.locator('.syna-living')).toHaveCount(0)
  await expect(page.locator('.bn-editor')).toContainText('Signing keys rotate every 90 days')
  await expect(bobPage.locator('.syna-living')).toHaveCount(0)
  await expect(bobEditor).toContainText('Signing keys rotate every 90 days')
  await bobContext.close()
})

test('a digest posted in a channel, run now, arrives there as the rule', async () => {
  const channel = await json(
    await context.request.post(`/api/v1/projects/${ids.atlas}/channels`, {
      data: { name: 'atlas-digest', level_rank: 10 },
    }),
  )
  await page.goto(`/w/${WORKSPACE}/automations/new?project=${ids.atlas}`)
  const sentence = page.getByRole('region', { name: 'What it does' })
  await page.getByRole('button', { name: /^When:/ }).click()
  await page.getByText('Only when run by hand', { exact: true }).click()
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: /^Then:/ }).click()
  await page.getByText('Write a digest', { exact: true }).click()
  await page.getByText('In a channel', { exact: true }).click()
  await page.getByRole('combobox', { name: 'Channel' }).selectOption({ label: '#atlas-digest' })
  await page.keyboard.press('Escape')
  await expect(sentence).toContainText('post what changed in #atlas-digest.')
  await page.getByRole('textbox', { name: 'Name' }).fill('Atlas digest')
  await page.getByRole('button', { name: 'Create rule' }).click()

  await expect(page.getByRole('heading', { name: 'Atlas digest', level: 1 })).toBeVisible()
  await expect(page.getByText('post what changed in #atlas-digest.')).toBeVisible()
  await expect(page.getByRole('link', { name: '#atlas-digest' })).toBeVisible()
  await page.getByRole('button', { name: 'Run now' }).click()
  runJobs()

  await page.getByRole('link', { name: '#atlas-digest' }).click()
  await expect(page).toHaveURL(new RegExp(`/messages/${channel.id}$`))
  const message = page.getByRole('article').filter({ hasText: 'Atlas digest' }).first()
  await expect(message).toBeVisible()
  await expect(message.getByText('Integration', { exact: true })).toBeVisible()
})
