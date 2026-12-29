import { createServer } from 'node:http'
import type { Server } from 'node:http'
import type { AddressInfo } from 'node:net'
import { expect, test } from '@playwright/test'
import type { APIRequestContext, BrowserContext, Page } from '@playwright/test'
import { startFakeModel } from './fakeModel'
import type { FakeModel } from './fakeModel'
import { signInAdmin, watchConsole } from './support'

// Asking Syna from a conversation: the "@" menu, "@Syna" typed in full, the thread where
// "Syna is answering…" turns into the answer with its sources, and where Syna is not offered.
// No real model is called: the workspace's models point at the fake, behind a gate that
// holds its answers until the test has seen the waiting row.
// Screenshots are written only when SYNA_E2E_SHOTS names a folder.
const SHOTS = process.env.SYNA_E2E_SHOTS

test.describe.configure({ mode: 'serial', timeout: 90_000 })

let fake: FakeModel
let gate: Server
let held: { promise: Promise<void>; release: () => void } | null = null
let adaContext: BrowserContext
let page: Page
let consoleLines: string[] = []
const lab = { slug: '', channel: '' }
const bare = { slug: '', channel: '' }

async function json<T>(response: Promise<{ ok(): boolean; json(): Promise<unknown> }>) {
  const done = await response
  expect(done.ok()).toBe(true)
  return (await done.json()) as T
}

/** A model provider that answers through the fake once the test lets it. */
async function startGate(upstream: string): Promise<Server> {
  const server = createServer((request, response) => {
    let raw = ''
    request.on('data', (chunk: Buffer) => (raw += chunk.toString()))
    request.on('end', () => {
      void (async () => {
        if (held && request.method === 'POST') await held.promise
        const answer = await fetch(`${upstream}${request.url}`, {
          method: request.method,
          headers: { 'content-type': 'application/json' },
          body: request.method === 'POST' ? raw : undefined,
        })
        response.writeHead(answer.status, {
          'content-type': answer.headers.get('content-type') ?? 'application/json',
        })
        response.end(Buffer.from(await answer.arrayBuffer()))
      })()
    })
  })
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
  return server
}

function hold() {
  let release = () => {}
  const promise = new Promise<void>((resolve) => (release = resolve))
  held = { promise, release }
}

function letGo() {
  held?.release()
  held = null
}

async function workspaceWithChannel(request: APIRequestContext, name: string) {
  const workspace = await json<{ id: string; slug: string }>(
    request.post('/api/v1/workspaces', { data: { name } }),
  )
  const project = (
    await json<{ id: string }[]>(request.get(`/api/v1/workspaces/${workspace.id}/projects`))
  )[0]!
  const channel = await json<{ id: string }>(
    request.post(`/api/v1/projects/${project.id}/channels`, { data: { name: 'launch' } }),
  )
  return { workspace, project, channel }
}

/** Opens a page and waits for its live connection, so that nothing posted next is missed. */
async function open(target: Page, path: string) {
  const socket = target.waitForEvent('websocket')
  await target.goto(path)
  await socket
  await target.waitForTimeout(400)
}

async function shot(target: Page, name: string) {
  if (SHOTS) await target.screenshot({ path: `${SHOTS}/${name}.png` })
}

const composer = (target: Page) => target.getByRole('textbox', { name: /^Message #launch/ })
const mentionMenu = (target: Page) => target.getByRole('listbox', { name: 'Mention' })

test.beforeAll(async ({ browser }) => {
  fake = await startFakeModel()
  gate = await startGate(fake.url.replace(/\/v1$/, ''))
  const gateUrl = `http://127.0.0.1:${(gate.address() as AddressInfo).port}/v1`
  adaContext = await browser.newContext()
  await signInAdmin(adaContext.request)
  const request = adaContext.request

  const made = await workspaceWithChannel(request, 'Mention Lab')
  lab.slug = made.workspace.slug
  lab.channel = made.channel.id
  await json(
    request.post('/api/v1/memory/items', {
      data: {
        kind: 'note',
        project_id: made.project.id,
        title: 'Release plan',
        body: 'Version 3.0 ships on March 3. The release manager tags the build.',
      },
    }),
  )
  for (const [slot, model] of [
    ['chat', 'fake-chat'],
    ['fast', 'fake-fast'],
  ]) {
    await json(
      request.put(`/api/v1/workspaces/${made.workspace.id}/models/${slot}`, {
        data: { provider: 'openai_compatible', model, base_url: gateUrl, api_key: 'sk-fake' },
      }),
    )
  }

  // A workspace without any model: Syna says so, and who can set one up.
  const plain = await workspaceWithChannel(request, 'Bare Lab')
  bare.slug = plain.workspace.slug
  bare.channel = plain.channel.id
  await json(
    request.post('/api/v1/memory/items', {
      data: {
        kind: 'note',
        project_id: plain.project.id,
        title: 'Release plan',
        body: 'Version 3.0 ships on March 3.',
      },
    }),
  )

  page = await adaContext.newPage()
  consoleLines = watchConsole(page)
})

test.afterAll(async () => {
  letGo()
  await adaContext?.close()
  if (gate) await new Promise((resolve) => gate.close(resolve))
  await fake?.close()
})

test('the @ menu offers Syna first; the thread shows it answering, then the answer with sources', async () => {
  await open(page, `/w/${lab.slug}/c/${lab.channel}`)
  // Said once, quietly, where a conversation starts.
  await expect(composer(page)).toHaveAccessibleName('Message #launch, or ask @Syna')
  await composer(page).click()
  await page.keyboard.type('@sy')
  const first = mentionMenu(page).getByRole('option').first()
  await expect(first).toContainText('Syna')
  await expect(first).toContainText('Answers from what everyone here can read')
  await shot(page, 'syna-menu')
  await page.keyboard.press('Enter')
  await page.keyboard.type('when does version 3.0 ship?')

  hold()
  await page.keyboard.press('Enter')
  // The asker's thread opens at once, where the answer will be written.
  await expect(page).toHaveURL(new RegExp(`/messages/${lab.channel}\\?thread=[0-9a-f-]{36}$`))
  const thread = page.getByRole('complementary', { name: 'Thread' })
  const answering = thread.getByRole('status').filter({ hasText: 'Syna is answering…' })
  await expect(answering).toBeVisible()
  // The question itself is a mention, drawn as a chip.
  await expect(
    page.getByRole('article').filter({ hasText: 'when does version 3.0 ship?' }).first(),
  ).toContainText('@Syna')
  await shot(page, 'syna-answering')

  letGo()
  const answer = thread.getByRole('article').filter({ hasText: 'Version 3.0 ships on March 3' })
  await expect(answer).toBeVisible({ timeout: 30_000 })
  await expect(answering).toHaveCount(0)
  await expect(answer).toContainText('Syna')
  // Its sources: a number in the text that opens what it cites, and the list below.
  const marker = answer.getByRole('link', { name: 'Source 1: Release plan' })
  // The number shows alone; its brackets have no size, so that copied text reads "March 3[1].".
  await expect(marker).toHaveText('[1]')
  await expect(marker).toHaveAttribute('href', /\/memories\//)
  await expect(answer.getByText('Sources', { exact: true })).toBeVisible()
  await expect(answer.getByRole('link', { name: /Release plan/ }).last()).toBeVisible()
  await expect(answer).not.toContainText('Sources:')
  await shot(page, 'syna-answered')
  expect(consoleLines).toEqual([])
})

test('"@Syna" typed in full asks too; without a model the reply says who can set one up', async () => {
  await open(page, `/w/${bare.slug}/c/${bare.channel}`)
  await composer(page).click()
  await page.keyboard.type('@Syna when does 3.0 ship?', { delay: 10 })
  // The menu closed at the space: Enter sends.
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(new RegExp(`/messages/${bare.channel}\\?thread=[0-9a-f-]{36}$`))
  const thread = page.getByRole('complementary', { name: 'Thread' })
  const reply = thread.getByRole('article').filter({ hasText: "I can't answer yet" })
  await expect(reply).toBeVisible({ timeout: 30_000 })
  await expect(reply).toContainText('A workspace admin can add one in Settings, under Models.')
  await expect(reply.getByRole('link', { name: 'Open Models' })).toHaveAttribute(
    'href',
    `/settings/w/${bare.slug}/models?open=ws.modelAnswers`,
  )
  // What was sent is the mention the server answers, never the plain words.
  const messages = await json<{ items: { body: string | null }[] }>(
    adaContext.request.get(`/api/v1/conversations/${bare.channel}/messages?limit=5`),
  )
  const asked = messages.items.find((item) => item.body?.includes('when does 3.0 ship?'))
  expect(asked?.body).toBe('[[syna]] when does 3.0 ship?')
  await shot(page, 'syna-no-model')
  expect(consoleLines).toEqual([])
})

test('editing a message offers no Syna, since an edit never asks it', async () => {
  await open(page, `/w/${bare.slug}/c/${bare.channel}`)
  await composer(page).click()
  await page.keyboard.type('A plain note')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('article').filter({ hasText: 'A plain note' })).toBeVisible()
  await composer(page).click()
  await page.keyboard.press('ArrowUp')
  const editing = page.getByRole('textbox', { name: 'Edit your message' })
  await expect(editing).toBeFocused()
  await page.keyboard.type(' @sy')
  await expect(mentionMenu(page)).toBeVisible()
  await expect(mentionMenu(page).getByRole('option', { name: /^Syna/ })).toHaveCount(0)
  await page.keyboard.press('Escape')
  await page.keyboard.press('Escape')
})

test('a guest is not offered Syna, and "@Syna" they type stays text', async ({ browser }) => {
  const workspaces = await json<{ id: string; slug: string }[]>(
    adaContext.request.get('/api/v1/workspaces'),
  )
  const workspaceId = workspaces.find((item) => item.slug === bare.slug)!.id
  const invited = await json<{ invites: { token: string }[] }>(
    adaContext.request.post(`/api/v1/workspaces/${workspaceId}/guests`, {
      data: { emails: ['partner@guest.example'], conversation_ids: [bare.channel] },
    }),
  )
  const guestContext = await browser.newContext()
  await json(
    guestContext.request.post(`/api/v1/auth/invites/${invited.invites[0]!.token}/accept`, {
      data: { name: 'Pat Partner', password: 'partner-pass-88' },
    }),
  )
  const guestPage = await guestContext.newPage()
  await open(guestPage, `/w/${bare.slug}/c/${bare.channel}`)
  const field = guestPage.getByRole('textbox', { name: 'Message #launch', exact: true })
  await field.click()
  await guestPage.keyboard.type('@Sy')
  await expect(mentionMenu(guestPage).getByRole('option', { name: /^Syna/ })).toHaveCount(0)
  await guestPage.keyboard.type('na hello from outside')
  // Nothing matches any more: the menu settles empty, and Enter sends.
  await expect(mentionMenu(guestPage).getByRole('option')).toHaveCount(0)
  await guestPage.keyboard.press('Enter')
  const posted = guestPage.getByRole('article').filter({ hasText: 'hello from outside' })
  await expect(posted).toContainText('@Syna hello from outside')
  // Posted as plain words: no mention, nothing for Syna to answer.
  await expect
    .poll(async () => {
      const messages = await json<{ items: { body: string | null; mentions: unknown[] }[] }>(
        adaContext.request.get(`/api/v1/conversations/${bare.channel}/messages?limit=5`),
      )
      const sent = messages.items.find((item) => item.body?.includes('hello from outside'))
      return sent && { body: sent.body, mentions: sent.mentions }
    })
    .toEqual({ body: '@Syna hello from outside', mentions: [] })
  await guestContext.close()
})
