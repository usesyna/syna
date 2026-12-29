import { expect, test } from '@playwright/test'
import type { APIRequestContext, Browser, BrowserContext, Page, Request } from '@playwright/test'
import { startFakeModel } from './fakeModel'
import type { FakeModel } from './fakeModel'

// Must match e2e/stack.py and the first account of app.spec.ts.
const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
// Mary reads up to Internal.
const mary = {
  name: 'Mary Somerville',
  email: 'mary@example.com',
  password: 'mechanism-of-heavens',
}

const WORKSPACE = 'ask-lab'
const BARE = 'ask-bare'
const AGENT = 'ask-agent'
const INTERNAL = 10
const CONFIDENTIAL = 30

// One story, told in order, in workspaces of its own. No real model is ever
// called: the workspace's models point at a fake that cites what it is given.
// An answer is followed to its end, which a loaded machine can take a while to reach: the waits
// below are long and the test is allowed as much.
test.describe.configure({ mode: 'serial', timeout: 120_000 })

let fake: FakeModel
let adaContext: BrowserContext
let maryContext: BrowserContext
let page: Page
let maryPage: Page
const notes: Record<string, string> = {}
let adaConversation = ''
let maryConversation = ''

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

async function json<T>(response: Promise<{ ok(): boolean; json(): Promise<unknown> }>) {
  const done = await response
  expect(done.ok()).toBe(true)
  return (await done.json()) as T
}

async function seed(request: APIRequestContext, browser: Browser) {
  const workspace = await json<{ id: string }>(
    request.post('/api/v1/workspaces', { data: { name: 'Ask Lab', slug: WORKSPACE } }),
  )
  const project = await json<{ id: string }>(
    request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Atlas', default_level_rank: INTERNAL },
    }),
  )
  const texts: [string, string][] = [
    [
      'Release process',
      'Releases ship every second Tuesday. The release manager tags the build and runs the smoke tests.',
    ],
    [
      'Release checklist',
      'Before releases ship, the release manager checks that migrations are reversible.',
    ],
    [
      'Parking rules',
      'Visitors park in the north lot. Badges for the garage come from the front desk.',
    ],
  ]
  for (const [title, body] of texts) {
    const note = await json<{ id: string }>(
      request.post('/api/v1/memory/items', {
        data: { kind: 'note', project_id: project.id, title, body },
      }),
    )
    notes[title] = note.id
  }
  for (const [slot, model] of [
    ['chat', 'fake-chat'],
    ['fast', 'fake-fast'],
  ]) {
    await json(
      request.put(`/api/v1/workspaces/${workspace.id}/models/${slot}`, {
        data: { provider: 'openai_compatible', model, base_url: fake.url, api_key: 'sk-fake' },
      }),
    )
  }

  // A workspace without any model: Ask still shows the best passages.
  const bare = await json<{ id: string }>(
    request.post('/api/v1/workspaces', { data: { name: 'Ask Bare', slug: BARE } }),
  )
  const bareProjects = await json<{ id: string }[]>(
    request.get(`/api/v1/workspaces/${bare.id}/projects`),
  )
  await json(
    request.post('/api/v1/memory/items', {
      data: {
        kind: 'note',
        project_id: bareProjects[0]!.id,
        title: 'Office hours',
        body: 'The Milan office opens at 8:00 on weekdays.',
      },
    }),
  )

  const invite = await json<{ token: string }>(
    request.post(`/api/v1/workspaces/${workspace.id}/invites`, {
      data: { email: mary.email, role: 'viewer', clearance_rank: INTERNAL, projects: [] },
    }),
  )
  const context = await browser.newContext()
  await json(
    context.request.post(`/api/v1/auth/invites/${invite.token}/accept`, {
      data: { name: mary.name, password: mary.password },
    }),
  )
  await context.close()
}

/**
 * Asks from the composer and waits until the answer is complete: the turn is busy (aria-busy)
 * for as long as the app follows the stream. The wait is generous for a loaded machine; it only
 * costs time when the answer is really slow.
 */
async function ask(target: Page, question: string) {
  const composer = target.getByRole('textbox', { name: 'Your question' })
  await composer.fill(question)
  await expect(target.getByRole('button', { name: 'Ask', exact: true })).toBeEnabled()
  await composer.press('Enter')
  const turn = target.getByRole('article', { name: question }).last()
  await expect(turn).toBeVisible()
  await expect(turn).not.toHaveAttribute('aria-busy', 'true', { timeout: 60_000 })
  return turn
}

async function holdProjects(target: Page, workspaceId: string) {
  let release!: () => void
  const pending = new Promise<void>((resolve) => {
    release = resolve
  })
  const path = `**/api/v1/workspaces/${workspaceId}/projects`
  await target.route(path, async (route) => {
    await pending
    await route.continue()
  })
  return { release, unroute: () => target.unroute(path) }
}

test.beforeAll(async ({ browser }) => {
  fake = await startFakeModel()
  adaContext = await browser.newContext()
  await signIn(adaContext.request)
  await seed(adaContext.request, browser)
  page = await adaContext.newPage()
  maryContext = await browser.newContext()
  const login = await maryContext.request.post('/api/v1/auth/login', {
    data: { email: mary.email, password: mary.password },
  })
  expect(login.ok()).toBe(true)
  maryPage = await maryContext.newPage()
})

test.afterAll(async () => {
  await adaContext?.close()
  await maryContext?.close()
  await fake?.close()
})

test('the screen opens ready to type, says what it does and that it only uses what you can read', async () => {
  // Every workspace by default; these answers stay in this workspace, where they are logged.
  await page.goto(`/w/${WORKSPACE}/ask?workspace=${WORKSPACE}`)
  await expect(page.getByRole('heading', { name: 'Ask Syna', level: 1 })).toBeVisible()
  // Said once, under the composer.
  await expect(page.getByText('Answers use only what you can access.')).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Your question' })).toBeFocused()
  await expect(page.getByRole('button', { name: 'History', exact: true })).toHaveAttribute(
    'aria-expanded',
    'false',
  )
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Where to start', level: 1 })).toBeVisible()
  await page.getByRole('button', { name: /Your activities/ }).click()
  const composer = page.getByRole('textbox', { name: 'Your question' })
  await expect(composer).toHaveValue(/What tasks are assigned to me/)
  await expect(page.getByRole('article')).toHaveCount(0)
  const question = (await composer.boundingBox())!
  const controls = (await page.getByRole('button', { name: 'Sources only' }).boundingBox())!
  expect(controls.y).toBeGreaterThanOrEqual(question.y + question.height)
})

test('a streamed answer previews cited passages and opens the full source', async () => {
  fake.delayMs = 30
  fake.title = 'releases ship'
  const turn = await ask(page, 'When do releases ship?')
  fake.title = null
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/ask/[0-9a-f-]{36}`))
  adaConversation = page.url().split('/ask/')[1]!.split('?')[0]!
  await expect(turn).toContainText('Releases ship every second Tuesday')
  const chip = turn.getByRole('button', { name: /^Source \d: Release process$/ })
  await expect(chip).toBeVisible()
  await expect(page.getByRole('heading', { name: 'releases ship', exact: true })).toBeVisible()
  const sources = turn.getByRole('region', { name: 'Sources' })
  await expect(sources.getByRole('button', { name: /^\d+ sources?$/ })).toHaveAttribute(
    'aria-expanded',
    'true',
  )
  await expect(sources.getByText('Release process')).toBeVisible()
  await expect(sources).toContainText('Atlas')
  await expect(sources).toContainText('Internal')
  await expect(turn.getByText('Model fake-chat')).toBeVisible()

  const preview = page.getByRole('dialog', { name: /^Source \d: Release process$/ })
  await chip.hover()
  await expect(preview).toBeVisible()
  await expect(preview).toContainText('The release manager tags the build')
  await expect(preview).toContainText('Atlas')
  await expect(preview).toContainText('Internal')
  await page.keyboard.press('Escape')
  await expect(preview).toBeHidden()
  await expect(chip).toBeFocused()

  await chip.click()
  await expect(preview).toBeVisible()
  await preview.getByRole('button', { name: 'Open', exact: true }).click()
  await expect(preview).toBeHidden()
  const panel = page.getByRole('complementary', { name: 'Source' })
  await expect(panel.getByRole('heading', { name: 'Release process' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(panel).toHaveCount(0)

  // Focus comes back to the composer for the next question.
  await expect(page.getByRole('textbox', { name: 'Your question' })).toBeVisible()
})

test('a citation opens on tap and fits a phone in dark mode', async ({ browser }) => {
  const viewport = { width: 320, height: 640 }
  const phone = await browser.newContext({
    storageState: await adaContext.storageState(),
    viewport,
    isMobile: true,
    hasTouch: true,
    colorScheme: 'dark',
  })
  try {
    const mobile = await phone.newPage()
    await mobile.goto(`/w/${WORKSPACE}/ask/${adaConversation}`)
    await expect(mobile.locator('html')).toHaveAttribute('data-theme', 'dark')
    await mobile.getByRole('button', { name: /^Source \d: Release process$/ }).tap()
    const preview = mobile.getByRole('dialog', { name: /^Source \d: Release process$/ })
    await expect(preview).toBeVisible()
    const box = (await preview.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.y).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(viewport.width)
    expect(box.y + box.height).toBeLessThanOrEqual(viewport.height)
    await preview.getByRole('button', { name: 'Open', exact: true }).tap()
    await expect(mobile).toHaveURL(
      new RegExp(`/w/${WORKSPACE}/memories/${notes['Release process']}$`),
    )
  } finally {
    await phone.close()
  }
})

test('history opens on demand beside the answer and as a full-screen sheet on a phone', async () => {
  const history = page.getByRole('button', { name: 'History', exact: true })
  const column = page.getByRole('complementary', { name: 'History' })
  await expect(column).toHaveCount(0)
  await page.keyboard.press('Control+Shift+y')
  await expect(column.getByRole('heading', { name: 'Today' })).toBeVisible()
  await expect(column.getByRole('link', { name: /releases ship/ })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'releases ship', exact: true })).toBeVisible()
  await history.click()
  await expect(column).toHaveCount(0)

  await page.getByRole('button', { name: 'Rename', exact: true }).click()
  await page.getByRole('textbox', { name: 'Conversation title' }).fill('Team release')
  await page.getByRole('textbox', { name: 'Conversation title' }).press('Enter')
  await expect(page.getByRole('heading', { name: 'Team release' })).toBeVisible()

  const desktop = page.viewportSize()!
  await page.setViewportSize({ width: 390, height: 844 })
  await page.reload()
  await expect(history).toHaveAttribute('aria-expanded', 'false')
  await history.click()
  const sheet = page.getByRole('dialog', { name: 'History' })
  await expect(sheet).toBeVisible()
  await expect(sheet).toHaveCSS('width', '390px')
  await expect(sheet).toHaveCSS('height', '844px')
  await sheet.getByRole('link', { name: /Team release/ }).click()
  await expect(sheet).toHaveCount(0)
  await page.setViewportSize(desktop)
})

test('a follow-up stays in the conversation and shows what was searched', async () => {
  fake.rewrite = 'Release checklist'
  const turn = await ask(page, 'And what is checked before?')
  fake.rewrite = null
  await expect(page).toHaveURL(new RegExp(`/ask/${adaConversation}`))
  await expect(turn).toContainText('Searched for')
  await expect(turn).toContainText('Release checklist')
  await expect(turn).toContainText('migrations are reversible')
  await expect(page.getByRole('article')).toHaveCount(2)

  // Up in the empty composer brings the last question back.
  const composer = page.getByRole('textbox', { name: 'Your question' })
  await composer.focus()
  await composer.press('ArrowUp')
  await expect(composer).toHaveValue('And what is checked before?')
  await composer.fill('')
})

test('feedback is acknowledged at once', async () => {
  const turn = page.getByRole('article', { name: 'When do releases ship?' })
  await turn.getByRole('button', { name: 'Helpful', exact: true }).click()
  await expect(turn.getByRole('button', { name: 'Helpful', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await expect(turn.getByText('Thanks, glad it helped.')).toBeVisible()

  const second = page.getByRole('article', { name: 'And what is checked before?' })
  await second.getByRole('button', { name: 'Not helpful' }).click()
  await page.getByRole('textbox', { name: 'What was wrong with this answer?' }).fill('Too short')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(second.getByText(/will see the question, without your name/)).toBeVisible()

  // The votes are saved with the conversation.
  await page.reload()
  await expect(
    page
      .getByRole('article', { name: 'When do releases ship?' })
      .getByRole('button', { name: 'Helpful', exact: true }),
  ).toHaveAttribute('aria-pressed', 'true')
})

test('a question the knowledge does not cover says so and offers what to do next', async () => {
  await page.getByRole('button', { name: 'New question' }).first().click()
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/ask\\?workspace=${WORKSPACE}$`))
  fake.mode = 'not_covered'
  const turn = await ask(page, 'When do releases ship to the moon?')
  fake.mode = 'answer'
  await expect(turn.getByText("Your workspace's knowledge doesn't cover this")).toBeVisible()
  await expect(turn.getByRole('button', { name: 'Rephrase the question' })).toBeVisible()
  await expect(turn.getByRole('button', { name: 'Search all my workspaces' })).toBeVisible()
  await expect(turn.getByText(/This question was added, without your name/)).toBeVisible()

  await turn.getByRole('button', { name: 'Rephrase the question' }).click()
  await expect(page.getByRole('textbox', { name: 'Your question' })).toHaveValue(
    'When do releases ship to the moon?',
  )
  await page.getByRole('textbox', { name: 'Your question' }).fill('')
})

test('when the model fails, the answer says so and can be asked again', async () => {
  fake.mode = 'fail'
  const turn = await ask(page, 'When do releases ship?')
  fake.mode = 'answer'
  await expect(turn.getByText("The model didn't finish this answer")).toBeVisible()
  await turn.getByRole('button', { name: 'Try again' }).click()
  const retried = page.getByRole('article', { name: 'When do releases ship?' }).last()
  await expect(retried).not.toHaveAttribute('aria-busy', 'true', { timeout: 60_000 })
  await expect(retried).toContainText('Releases ship every second Tuesday')
})

test('a stream that breaks midway is explained, and nothing is lost but the answer', async () => {
  await page.getByRole('button', { name: 'New question' }).first().click()
  await page.route('**/api/v1/ask/stream', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'text/event-stream',
      body: 'event: start\ndata: {"query":"q","sources":[]}\n\nevent: token\ndata: {"text":"Releases ship"}\n\n',
    }),
  )
  const turn = await ask(page, 'When is the next release?')
  await page.unroute('**/api/v1/ask/stream')
  await expect(turn.getByText('The answer was interrupted')).toBeVisible({ timeout: 60_000 })
  await expect(turn.getByRole('button', { name: 'Ask again' })).toBeVisible()
})

test('without a model, the best passages are shown instead', async () => {
  await page.goto(`/w/${BARE}/ask?workspace=${BARE}`)
  const turn = await ask(page, 'When does the office open?')
  await expect(turn.getByText('No model is set up to write answers yet')).toBeVisible()
  await expect(turn.getByRole('region', { name: 'Best matching passages' })).toContainText(
    'Office hours',
  )
  await expect(turn.getByRole('link', { name: 'Set up a model' })).toHaveAttribute(
    'href',
    `/settings/w/${BARE}/models?open=ws.modelAnswers`,
  )
})

test('the command palette asks the typed question', async () => {
  await page.goto(`/w/${WORKSPACE}`)
  await page.getByRole('button', { name: /Search or jump to/ }).click()
  await page.getByRole('combobox').fill('When do releases ship?')
  await page.getByRole('option', { name: /^Ask Syna: “When do releases ship\?”/ }).click()
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/ask/[0-9a-f-]{36}`), { timeout: 60_000 })
  await expect(page.getByRole('article', { name: 'When do releases ship?' })).toContainText(
    'Releases ship every second Tuesday',
  )
})

test('conversations are private: another member cannot open one', async () => {
  await maryPage.goto(`/w/${WORKSPACE}/ask/${adaConversation}`)
  await expect(
    maryPage.getByRole('heading', { name: "This conversation isn't available" }),
  ).toBeVisible()
  await expect(maryPage.getByText('When do releases ship?')).toHaveCount(0)
})

test('an answer whose source can no longer be read is withheld, the question stays', async () => {
  await maryPage.goto(`/w/${WORKSPACE}/ask?workspace=${WORKSPACE}`)
  const turn = await ask(maryPage, 'Where do visitors park?')
  await expect(turn).toContainText('Visitors park in the north lot')
  maryConversation = maryPage.url().split('/ask/')[1]!

  const raised = await adaContext.request.put(
    `/api/v1/memory/items/${notes['Parking rules']}/level`,
    {
      data: { level_rank: CONFIDENTIAL },
    },
  )
  expect(raised.ok()).toBe(true)

  await maryPage.goto(`/w/${WORKSPACE}/ask/${maryConversation}`)
  const reopened = maryPage.getByRole('article', { name: 'Where do visitors park?' })
  await expect(reopened.getByText('This answer is no longer shown')).toBeVisible()
  await expect(reopened.getByText('Some sources are no longer available')).toBeVisible()
  await expect(maryPage.getByText('Visitors park in the north lot')).toHaveCount(0)
  await expect(maryPage.getByText('Parking rules')).toHaveCount(0)
})

test('the unanswered questions are for admins, never with who asked', async () => {
  await page.goto(`/w/${WORKSPACE}/ask`)
  await page.getByRole('button', { name: 'History', exact: true }).click()
  await page.getByRole('link', { name: 'Unanswered questions' }).click()
  await expect(page.getByRole('heading', { name: 'Unanswered questions', level: 2 })).toBeVisible()
  await expect(page.getByText(/never records who asked/)).toBeVisible()
  const list = page.getByRole('list', { name: 'Unanswered questions' })
  await expect(list.getByText('When do releases ship to the moon?')).toBeVisible()
  await expect(list.getByText('And what is checked before?')).toBeVisible()
  await expect(list.getByText('Too short')).toBeVisible()
  await expect(list).not.toContainText(ada.name)

  const entry = list.getByRole('listitem').filter({ hasText: 'When do releases ship to the moon?' })
  await entry.getByRole('button', { name: 'Dismiss' }).click()
  await expect(list.getByText('When do releases ship to the moon?')).toHaveCount(0)
  await page.getByRole('radio', { name: 'Dismissed' }).click()
  await expect(list.getByText('When do releases ship to the moon?')).toBeVisible()
})

test('a viewer has no unanswered questions list', async () => {
  await maryPage.goto(`/w/${WORKSPACE}/ask`)
  await maryPage.getByRole('button', { name: 'History', exact: true }).click()
  await expect(maryPage.getByRole('link', { name: 'Unanswered questions' })).toHaveCount(0)
  await maryPage.goto(`/w/${WORKSPACE}/health/unanswered`)
  await expect(maryPage.getByRole('heading', { name: 'For admins and editors' })).toBeVisible()
})

test('too many questions in a short time: the wait is shown and the question kept', async () => {
  for (let index = 0; index < 30; index += 1) {
    const response = await maryContext.request.post('/api/v1/ask', {
      data: { question: `Parking ${index}`, mode: 'sources_only' },
    })
    if (response.status() === 429) break
  }
  await maryPage.goto(`/w/${WORKSPACE}/ask`)
  const composer = maryPage.getByRole('textbox', { name: 'Your question' })
  await composer.fill('Where do visitors park?')
  await composer.press('Enter')
  await expect(maryPage.getByRole('alert')).toContainText(
    /You've asked a lot of questions in a short time\. You can ask again in \d+ (seconds|minutes?)/,
  )
  await expect(composer).toHaveValue('Where do visitors park?')
})

// Agent mode: a workspace whose chat model accepts tools. The fake calls the tools it is told
// to, one per round, then writes its answer; a write is only proposed until it is confirmed.
test('agent mode reads with tools and proposes a page, written only once confirmed', async () => {
  const request = adaContext.request
  const workspace = await json<{ id: string }>(
    request.post('/api/v1/workspaces', { data: { name: 'Ask Agent', slug: AGENT } }),
  )
  const project = await json<{ id: string }>(
    request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Atlas', default_level_rank: INTERNAL },
    }),
  )
  await json(
    request.post('/api/v1/memory/items', {
      data: {
        kind: 'note',
        project_id: project.id,
        title: 'Release process',
        body: 'Releases ship every second Tuesday. The release manager tags the build.',
      },
    }),
  )
  for (const [slot, model] of [
    ['chat', 'fake-chat'],
    ['fast', 'fake-fast'],
  ]) {
    await json(
      request.put(`/api/v1/workspaces/${workspace.id}/models/${slot}`, {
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

  fake.agent = {
    calls: [
      { name: 'search', arguments: { query: 'release process' } },
      {
        name: 'create_page',
        arguments: {
          project_id: project.id,
          title: 'Release summary',
          markdown: '# Release summary\n\nReleases ship every second Tuesday.',
        },
      },
    ],
    answer: 'I proposed a page with the release process: it waits for your confirmation.',
  }
  const projects = await holdProjects(page, workspace.id)
  const question = 'Make a page about the release process'
  const checkComposerAndRelease = async () => {
    try {
      await expect(page.getByRole('textbox', { name: 'Your question' })).toHaveValue(question)
      await expect(page.getByRole('button', { name: 'Ask', exact: true })).toBeDisabled()
    } finally {
      projects.release()
    }
  }
  let turn
  try {
    await page.goto(`/w/${AGENT}/ask?project=atlas`)
    await expect(page.getByRole('switch', { name: 'Agent' })).toHaveAttribute(
      'aria-checked',
      'true',
    )
    const [answer] = await Promise.all([ask(page, question), checkComposerAndRelease()])
    turn = answer
  } finally {
    fake.agent = null
    projects.release()
    await projects.unroute()
  }

  // The steps fold into one line; opened, they name the tools and nothing they read.
  const steps = turn.getByRole('button', { name: /Searched, proposed 1 change/ })
  await steps.click()
  await expect(turn.getByRole('listitem').filter({ hasText: 'Proposed a page' })).toBeVisible()

  const proposal = turn.getByRole('group', { name: /Create page Release summary/ })
  await expect(proposal).toContainText('in Atlas')
  await expect(proposal).toContainText(/readable by \d+ (person|people)/)
  await expect(proposal).toContainText('Internal')
  await proposal.getByRole('button', { name: 'Preview and edit' }).click()
  await expect(proposal).toContainText('Releases ship every second Tuesday.')
  // It was made from an Internal note: Public is not offered.
  const levels = proposal.getByRole('combobox', { name: 'Level' }).getByRole('option')
  await expect(levels).not.toContainText(['Public'])

  await proposal.getByRole('button', { name: /Confirm/ }).click()
  await expect(proposal).toContainText('Done', { timeout: 30_000 })
  const open = proposal.getByRole('link', { name: 'Open' })
  await expect(open).toHaveAttribute('href', /\/pages\/[0-9a-f-]{36}$/)

  // Reopened, the conversation keeps its steps and the proposal with its status.
  await page.reload()
  const saved = page.getByRole('article', { name: 'Make a page about the release process' })
  await expect(saved.getByRole('button', { name: /Searched, proposed 1 change/ })).toBeVisible()
  await expect(saved.getByRole('group', { name: /Create page Release summary/ })).toContainText(
    'Done',
  )
  await saved.getByRole('link', { name: 'Open' }).click()
  await expect(page.getByRole('heading', { name: 'Release summary' }).first()).toBeVisible()
})

test('an answer becomes a page proposal from its footer, and can be discarded', async () => {
  await page.goto(`/w/${AGENT}/ask?project=atlas`)
  // Off, the question is answered from passages.
  const toggle = page.getByRole('switch', { name: 'Agent' })
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-checked', 'false')
  const turn = await ask(page, 'When do releases ship?')
  await expect(turn).toContainText('Releases ship every second Tuesday')
  await expect(turn.getByRole('button', { name: /Searched/ })).toHaveCount(0)

  await turn.getByRole('button', { name: 'Save as a page, task or fact' }).click()
  await page.getByRole('menuitem', { name: 'Save as page' }).click()
  const proposal = turn.getByRole('group', { name: /Create page When do releases ship\?/ })
  await expect(proposal).toBeFocused()
  await expect(proposal).toContainText('Internal')
  await proposal.getByRole('button', { name: 'Discard' }).click()
  await expect(proposal).toContainText('Discarded')
  await expect(proposal.getByRole('button', { name: /Confirm/ })).toHaveCount(0)
})

test('agent mode is off for questions of every workspace, and says why', async () => {
  await page.goto(`/w/${AGENT}/ask?scope=all`)
  const toggle = page.getByRole('switch', { name: 'Agent' })
  await expect(toggle).toHaveAttribute('aria-checked', 'false')
  await expect(toggle).toHaveAttribute('aria-disabled', 'true')
  await expect(page.getByText(/Agent mode works in one workspace or project/)).toBeVisible()
})

test('a new question from saved project history waits for that project to load', async () => {
  const request = adaContext.request
  const workspaces = await json<{ id: string; slug: string }[]>(request.get('/api/v1/workspaces'))
  const workspace = workspaces.find(({ slug }) => slug === WORKSPACE)!
  const projects = await json<{ id: string; slug: string }[]>(
    request.get(`/api/v1/workspaces/${workspace.id}/projects`),
  )
  const project = projects.find(({ slug }) => slug === 'atlas')!
  const original = 'When do releases ship?'
  const saved = await json<{ conversation_id: string }>(
    request.post('/api/v1/ask', { data: { question: original, project_id: project.id } }),
  )

  const projectsPending = await holdProjects(page, workspace.id)
  const sent: Request[] = []
  const capture = (request: Request) => {
    if (request.method() === 'POST' && request.url().endsWith('/api/v1/ask/stream'))
      sent.push(request)
  }
  page.on('request', capture)
  const composer = page.getByRole('textbox', { name: 'Your question' })
  const question = 'What changed?'
  try {
    try {
      await page.goto(`/w/${WORKSPACE}/ask/${saved.conversation_id}`)
      await expect(page.getByRole('article', { name: original })).toBeVisible()
      await page.getByRole('button', { name: 'New question', exact: true }).click()
      const newQuestion = `/w/${WORKSPACE}/ask?workspace_id=${workspace.id}&project_id=${project.id}`
      await expect(page).toHaveURL(newQuestion)
      await page.goBack()
      await expect(page.getByRole('article', { name: original })).toBeVisible()
      await page.keyboard.press('Control+j')
      await expect(page).toHaveURL(newQuestion)
      await composer.fill(question)
      await expect(page.getByRole('button', { name: 'Ask', exact: true })).toBeDisabled()
      await composer.press('Enter')
      await expect(composer).toHaveValue(question)
      expect(sent).toHaveLength(0)
    } finally {
      projectsPending.release()
    }
    await expect(
      page.getByRole('button', { name: 'Search in: Ask Lab / Atlas. Change' }),
    ).toBeVisible()
    expect(sent).toHaveLength(0)
    await ask(page, question)
    expect(sent).toHaveLength(1)
    expect(sent[0]!.postDataJSON()).toMatchObject({
      question,
      workspace_id: workspace.id,
      project_id: project.id,
    })
  } finally {
    page.off('request', capture)
    await projectsPending.unroute()
  }
})

test('a generic starter waits for the requested project and keeps it when retried', async () => {
  const workspaces = await json<{ id: string; slug: string }[]>(
    adaContext.request.get('/api/v1/workspaces'),
  )
  const workspace = workspaces.find(({ slug }) => slug === WORKSPACE)!
  const projects = await json<{ id: string; slug: string }[]>(
    adaContext.request.get(`/api/v1/workspaces/${workspace.id}/projects`),
  )
  const project = projects.find(({ slug }) => slug === 'atlas')!
  const question = 'What changed recently?'
  const updated = 'The deployment window changed recently to Friday.'
  await json(
    adaContext.request.post('/api/v1/memory/items', {
      data: { kind: 'note', project_id: project.id, title: 'Recent changes', body: updated },
    }),
  )
  const topic = await json<{ id: string; title: string }>(
    adaContext.request.post(`/api/v1/projects/${project.id}/pages`, {
      data: { title: 'Warehouse inventory' },
    }),
  )
  await page.route('**/api/v1/ask/starter-topic*', (route) =>
    route.fulfill({ json: { page_id: topic.id, title: topic.title } }),
  )
  const requested = (request: Request) =>
    request.method() === 'POST' && request.url().endsWith('/api/v1/ask/stream')
  let releaseProjects!: () => void
  const projectsPending = new Promise<void>((resolve) => {
    releaseProjects = resolve
  })
  const projectsPath = `**/api/v1/workspaces/${workspace.id}/projects`
  await page.route(projectsPath, async (route) => {
    await projectsPending
    await route.continue()
  })
  const sent: Request[] = []
  const capture = (request: Request) => {
    if (requested(request)) sent.push(request)
  }
  page.on('request', capture)
  const composer = page.getByRole('textbox', { name: 'Your question' })
  const starter = page.getByRole('button', { name: `What changed ${question}`, exact: true })
  try {
    await page.goto(`/w/${WORKSPACE}/ask?project=${project.slug}`)
    await expect(
      page.getByRole('status').filter({
        hasText: 'Loading the requested workspace or project',
      }),
    ).toBeVisible()
    await starter.click()
    await expect(page.getByRole('button', { name: 'Ask', exact: true })).toBeDisabled()
    await composer.press('Enter')
    await expect(composer).toHaveValue(question)
    expect(sent).toHaveLength(0)
  } finally {
    releaseProjects()
  }

  await expect(
    page.getByRole('button', { name: 'Search in: Ask Lab / Atlas. Change' }),
  ).toBeVisible()
  expect(sent).toHaveLength(0)
  await page.unroute(projectsPath)
  page.off('request', capture)
  const toggle = page.getByRole('switch', { name: 'Agent' })
  if ((await toggle.getAttribute('aria-checked')) === 'true') await toggle.click()
  await expect(page.getByText(topic.title, { exact: false })).toHaveCount(0)

  fake.mode = 'fail'
  const initial = page.waitForRequest(requested)
  try {
    await composer.press('Enter')
    await expect(
      page.getByRole('article', { name: question }).getByRole('button', { name: 'Try again' }),
    ).toBeVisible()
  } finally {
    fake.mode = 'answer'
  }
  expect((await initial).postDataJSON()).toEqual({
    question,
    mode: 'answer',
    workspace_id: workspace.id,
    project_id: project.id,
  })

  const [retry] = await Promise.all([
    page.waitForRequest(requested),
    page.getByRole('button', { name: 'Try again' }).click(),
  ])
  const conversationId = page.url().split('/ask/')[1]!
  expect(retry.postDataJSON()).toEqual({
    question,
    mode: 'answer',
    conversation_id: conversationId,
  })
  await expect(page.getByRole('article', { name: question }).last()).toContainText(
    updated.slice(0, -1),
  )
  await page.unroute('**/api/v1/ask/starter-topic*')
})

test('an unavailable project blocks the starter until the user changes scope', async () => {
  const question = 'What changed recently?'
  const composer = page.getByRole('textbox', { name: 'Your question' })
  const send = page.getByRole('button', { name: 'Ask', exact: true })
  await page.goto(`/w/${WORKSPACE}/ask?project=unavailable`)
  await expect(page.getByRole('alert')).toContainText(
    'The requested workspace or project is unavailable.',
  )
  await page.getByRole('button', { name: `What changed ${question}`, exact: true }).click()
  await composer.press('Enter')
  await expect(send).toBeDisabled()
  await expect(composer).toHaveValue(question)
  await expect(page.getByRole('article')).toHaveCount(0)

  await page.getByRole('button', { name: 'Search in: Scope unavailable. Change' }).click()
  await page.getByRole('combobox', { name: 'Filter workspaces and projects' }).fill('Atlas')
  await page.getByRole('option', { name: /Atlas\s*Ask Lab/ }).click()
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(send).toBeEnabled()
  await expect(composer).toHaveValue(question)
})
