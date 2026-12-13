import { expect, test } from '@playwright/test'
import type { APIResponse, BrowserContext } from '@playwright/test'
import { signInAdmin } from './support'

const password = 'global-messages-test'
const peer = { email: 'marco@example.com', name: 'Marco Rossi', password }
const guest = { email: 'guest@example.com', name: 'Gina Guest', password }

async function data<T>(response: APIResponse): Promise<T> {
  expect(response.ok(), response.url()).toBeTruthy()
  return response.json() as Promise<T>
}

function gate() {
  let resolve!: () => void
  const promise = new Promise<void>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

type Workspace = { id: string; slug: string }
type Conversation = { id: string }
type Person = { user: { id: string } }

async function dm(context: BrowserContext, ws: Workspace, person: Person) {
  return data<Conversation>(
    await context.request.post(`/api/v1/workspaces/${ws.id}/direct-conversations`, {
      data: { user_ids: [person.user.id] },
    }),
  )
}

async function say(context: BrowserContext, conversation: Conversation, body: string) {
  return data<{ id: string; seq: number }>(
    await context.request.post(`/api/v1/conversations/${conversation.id}/messages`, {
      data: { body },
    }),
  )
}

test('global Messages keeps the selected workspace, merges history and respects guest access', async ({
  browser,
}) => {
  test.setTimeout(150_000)
  const owner = await browser.newContext()
  const member = await browser.newContext()
  const visitor = await browser.newContext()
  const selectedPeer = await browser.newContext()
  try {
    await signInAdmin(owner.request)
    // Earlier specs leave unread conversations of their own in the shared instance.
    expect((await owner.request.put('/api/v1/global-messages/read')).ok()).toBeTruthy()
    const ada = await data<Person>(await owner.request.get('/api/v1/auth/me'))
    const acme = await data<Workspace>(
      await owner.request.post('/api/v1/workspaces', { data: { name: 'Acme' } }),
    )
    const studio = await data<Workspace>(
      await owner.request.post('/api/v1/workspaces', { data: { name: 'Studio' } }),
    )
    await data<Workspace>(
      await owner.request.post('/api/v1/workspaces', { data: { name: 'Private studio' } }),
    )
    const invite = async (workspace: Workspace) =>
      data<{ token: string }>(
        await owner.request.post(`/api/v1/workspaces/${workspace.id}/invites`, {
          data: { email: peer.email, role: 'editor', clearance_rank: 10 },
        }),
      )
    const firstInvite = await invite(acme)
    const marco = await data<Person>(
      await member.request.post(`/api/v1/auth/invites/${firstInvite.token}/accept`, {
        data: { name: peer.name, password },
      }),
    )
    const secondInvite = await invite(studio)
    await data(
      await member.request.post(`/api/v1/auth/invites/${secondInvite.token}/accept`, { data: {} }),
    )

    const inStudio = await dm(owner, studio, marco)
    const studioHistory = await say(member, inStudio, 'Studio history')
    const page = await owner.newPage()
    await page.addInitScript(
      ({ id, slug }) => {
        localStorage.setItem(`syna.sidebar.mode.${id}`, 'solo')
        localStorage.setItem('syna.workspace', slug)
      },
      { id: ada.user.id, slug: acme.slug },
    )
    await page.goto(`/w/${acme.slug}/c`)
    const sidebar = page.getByRole('navigation', { name: 'Messages', exact: true })
    await sidebar.getByRole('link', { name: 'All messages' }).click()
    const list = page.getByRole('complementary', { name: 'All messages' })
    await expect(list).toBeVisible()
    await expect(sidebar.getByRole('link', { name: 'All messages' }).getByText('1')).toBeVisible()
    await expect(list.getByText('1 to read', { exact: true })).toBeVisible()
    await expect(list.getByRole('radio', { name: 'Direct 1' })).toBeVisible()
    await page.keyboard.press('u')
    await expect(list.getByRole('checkbox', { name: /Unread only/ })).toBeChecked()
    await expect(list.getByRole('link', { name: /Marco Rossi/ })).toBeVisible()
    await page.keyboard.press('j')
    await expect(list.getByRole('link', { name: /Marco Rossi/ })).toBeFocused()
    await page.keyboard.press('k')
    await page.keyboard.press('Enter')
    await expect(page).toHaveURL(new RegExp(`/messages/${inStudio.id}\\?list=1$`))
    await expect(list).toBeVisible()
    await expect(page.getByRole('log').getByText('Studio history', { exact: true })).toBeVisible()
    expect(await page.evaluate(() => localStorage.getItem('syna.workspace'))).toBe(acme.slug)
    await expect(page.getByRole('button', { name: /Switch workspace.*Acme/i })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page).toHaveURL(/\/messages$/)

    await list.getByRole('button', { name: 'New message' }).click()
    const compose = page.getByRole('dialog', { name: 'New message' })
    await compose.getByRole('combobox', { name: 'Filter by workspace' }).selectOption(studio.id)
    await compose.getByRole('option', { name: /Marco Rossi/ }).click()
    await compose.getByRole('button', { name: 'Open conversation' }).click()
    await expect(page).toHaveURL(new RegExp(`/messages/${inStudio.id}\\?list=1$`))
    await expect(page.getByRole('button', { name: /Switch workspace.*Acme/i })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page).toHaveURL(/\/messages$/)

    const inAcme = await dm(owner, acme, marco)
    const acmeHistory = await say(member, inAcme, 'Acme history')
    await data(await owner.request.put(`/api/v1/messages/${studioHistory.id}/pin`))
    await data(
      await owner.request.post(`/api/v1/conversations/${inAcme.id}/scheduled-messages`, {
        data: {
          body: 'Schedule stays in Acme',
          send_at: new Date(Date.now() + 60 * 60 * 1000).toISOString(),
        },
      }),
    )
    await data(
      await owner.request.patch(`/api/v1/conversations/${inStudio.id}/preferences`, {
        data: { muted: true },
      }),
    )
    await expect(sidebar.getByRole('link', { name: /Marco Rossi/ })).toBeVisible()
    await sidebar.getByRole('link', { name: /Marco Rossi/ }).click()
    await expect(list).toHaveCount(0)
    await expect(page.getByRole('log').getByText('Studio history', { exact: true })).toBeVisible()
    await expect(page.getByText('Acme history', { exact: true })).toBeVisible()
    await expect(page.getByText('From Studio', { exact: true })).toBeVisible()
    await expect(page.getByText('From Acme', { exact: true })).toBeVisible()
    await expect(page.getByText(/are now one thread/)).toBeVisible()
    const explanation = page.getByRole('region', { name: 'One thread with Marco Rossi' })
    await expect(explanation.getByText('1 message', { exact: true })).toHaveCount(2)
    for (const label of ['Pinned', 'Scheduled', 'Who can read it']) {
      await expect(explanation.getByText(label, { exact: true })).toBeVisible()
    }
    await expect(explanation.getByText(/1 pinned message remains available/)).toBeVisible()
    await expect(explanation.getByText(/Your 1 scheduled message keeps/)).toBeVisible()
    await expect(page.getByRole('img', { name: 'Notifications muted' })).toBeVisible()
    await explanation.getByRole('button', { name: 'Got it' }).click()

    await expect(page.getByRole('heading', { name: 'Marco Rossi', level: 1 })).toBeAttached()
    const profileButton = page.getByRole('button', { name: 'Profile', exact: true })
    await profileButton.hover()
    // The card that opens has the way to the whole profile too.
    await expect(profileButton).toHaveCount(2)
    await expect(page.getByText('Workspaces in common', { exact: true })).toBeVisible()
    await profileButton.last().click()
    const profile = page
      .getByRole('complementary', { name: 'Profile' })
      .or(page.getByRole('dialog', { name: 'Profile' }))
    await expect(profile.getByText('Acme', { exact: true })).toBeVisible()
    await expect(profile.getByText('Studio', { exact: true })).toBeVisible()
    await expect(profile.getByText('Editor', { exact: true })).toHaveCount(2)
    await expect(profile.getByText('Private studio')).toHaveCount(0)

    await page.goto(`/messages/${inAcme.id}?list=1`)
    await expect(list.getByText('2 spaces in common', { exact: true })).toBeVisible()
    await owner.grantPermissions(['clipboard-read', 'clipboard-write'])
    const studioRow = page.locator(`[data-message-id="${studioHistory.id}"]`)
    await studioRow.hover()
    await studioRow.getByRole('button', { name: 'More actions' }).click()
    await page.getByRole('menuitem', { name: 'Copy link' }).click()
    await expect
      .poll(() => page.evaluate(() => navigator.clipboard.readText()))
      .toContain(`/messages/${inStudio.id}?`)
    const shareLink = await page.evaluate(() => navigator.clipboard.readText())

    await expect
      .poll(async () => {
        const result = await data<{
          sources: { conversation_id: string; last_read_seq: number }[]
        }>(await owner.request.get(`/api/v1/global-messages/conversations/${inAcme.id}`))
        return result.sources.find((source) => source.conversation_id === inAcme.id)?.last_read_seq
      })
      .toBe(acmeHistory.seq)
    const acmeRow = page.locator(`[data-message-id="${acmeHistory.id}"]`)
    const unreadMarker = page.getByRole('separator', { name: 'New messages from here' })
    await expect(unreadMarker).toHaveCount(0)
    await acmeRow.hover()
    await acmeRow.getByRole('button', { name: 'More actions' }).click()
    await page.getByRole('menuitem', { name: 'Mark unread from here' }).click()
    await expect(unreadMarker).toBeVisible()
    await list.getByRole('button', { name: 'Mark all as read' }).click()
    await expect(list.getByText('0 to read', { exact: true })).toBeVisible()

    await test.step('mark all as read is available when the unread thread is on a later page', async () => {
      await page.route('**/api/v1/global-messages/conversations?**', async (route) => {
        const response = await route.fetch()
        const result = await response.json()
        await route.fulfill({
          response,
          json: {
            ...result,
            unread_total: 1,
            next_cursor: 'older',
            items: result.items.filter((row: { unread_count: number }) => !row.unread_count),
          },
        })
      })
      await page.goto('/messages')
      await expect(list.getByText('1 to read', { exact: true })).toBeVisible()
      await expect(list.getByRole('button', { name: 'Mark all as read' })).toBeVisible()
      await page.unrouteAll({ behavior: 'wait' })
      await page.goto(`/messages/${inAcme.id}?list=1`)
      await expect(page.getByRole('log')).toContainText('Acme history')
    })

    const editor = page.locator('.syna-composer [contenteditable="true"]')
    const waitForTarget = (id: string) =>
      page.waitForResponse(
        async (response) =>
          new URL(response.url()).pathname ===
            `/api/v1/global-messages/conversations/${inAcme.id}` &&
          response.request().method() === 'GET' &&
          response.ok() &&
          (await response.json()).target.id === id,
        { timeout: 10_000 },
      )
    await editor.fill('Draft preserved across workspaces')
    const switchedToStudio = waitForTarget(inStudio.id)
    const studioActivity = await say(member, inStudio, 'New activity changes destination')
    await switchedToStudio
    await expect(
      page.getByRole('log').getByText('New activity changes destination', { exact: true }),
    ).toBeVisible()
    await expect(editor).toHaveText('Draft preserved across workspaces')
    await expect
      .poll(() =>
        page.evaluate(() =>
          Object.entries(localStorage).some(
            ([key, value]) =>
              key.startsWith('syna.draft.') && value.includes('Draft preserved across workspaces'),
          ),
        ),
      )
      .toBeTruthy()
    await page.reload()
    await expect(editor).toHaveText('Draft preserved across workspaces')
    await expect(studioRow.getByText('From Studio', { exact: true })).toBeVisible()
    await expect(acmeRow.getByText('From Acme', { exact: true })).toBeVisible()
    const switchedToAcme = waitForTarget(inAcme.id)
    const deleted = await member.request.delete(`/api/v1/messages/${studioActivity.id}`)
    expect(deleted.ok()).toBeTruthy()
    await switchedToAcme
    const uploaded = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === `/api/v1/conversations/${inAcme.id}/attachments` &&
        response.ok(),
    )
    await page.locator('.syna-composer input[type=file]').setInputFiles({
      name: 'routing.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from('upload to the current workspace'),
    })
    await uploaded
    const requests: string[] = []
    await page.route(
      `**/api/v1/global-messages/conversations/${inAcme.id}/messages`,
      async (route) => {
        if (route.request().method() === 'POST') {
          requests.push(route.request().postDataJSON().attachment_conversation_id)
          if (requests.length === 1) await say(member, inStudio, 'Destination changes during send')
        }
        await route.continue()
      },
    )
    await page.getByRole('button', { name: 'Send', exact: true }).click()
    const sentRow = page
      .getByRole('article')
      .filter({ hasText: 'Draft preserved across workspaces' })
    await expect(sentRow.getByText('routing.txt', { exact: true })).toBeVisible()
    await expect(sentRow.getByText('From Studio', { exact: true })).toHaveCount(0)
    expect(requests).toEqual([inAcme.id, inStudio.id])

    await test.step('escape in the composer leaves an in-flight paste upload alone', async () => {
      const held = gate()
      const started = gate()
      const uploads = `**/api/v1/conversations/${inStudio.id}/attachments`
      await page.route(uploads, async (route) => {
        started.resolve()
        await held.promise
        await route.continue()
      })
      try {
        await editor.focus()
        await editor.evaluate((element) => {
          const clipboardData = new DataTransfer()
          clipboardData.items.add(new File(['draft'], 'pasted.txt', { type: 'text/plain' }))
          element.dispatchEvent(new ClipboardEvent('paste', { clipboardData, bubbles: true }))
        })
        await started.promise
        await editor.press('Escape')
        await expect(page).toHaveURL(new RegExp(`/messages/${inAcme.id}\\?list=1$`))
        held.resolve()
        await expect(page.getByRole('button', { name: 'Send', exact: true })).toBeEnabled()
        await page.getByRole('button', { name: 'Remove pasted.txt' }).click()
      } finally {
        held.resolve()
        await page.unroute(uploads)
      }
    })

    await test.step('a successful send from a closed composer cannot erase the next draft', async () => {
      const messages = '**/api/v1/global-messages/conversations/*/messages'
      const posted = gate()
      const held = gate()
      await page.route(messages, async (route) => {
        if (route.request().method() !== 'POST') return route.fallback()
        const response = await route.fetch()
        expect(response.status()).toBe(201)
        posted.resolve()
        await held.promise
        await route.fulfill({ response })
      })
      const savedDraft = (body: string, file: string) =>
        page.evaluate(
          ({ body, file }) =>
            Object.entries(localStorage).some(
              ([key, value]) =>
                key.startsWith('syna.draft.') && value.includes(body) && value.includes(file),
            ),
          { body, file },
        )
      try {
        await editor.fill('First outgoing draft')
        await page.locator('.syna-composer input[type=file]').setInputFiles({
          name: 'first-draft.txt',
          mimeType: 'text/plain',
          buffer: Buffer.from('the first pending upload'),
        })
        await expect.poll(() => savedDraft('First outgoing draft', 'first-draft.txt')).toBeTruthy()
        await page.getByRole('button', { name: 'Send', exact: true }).click()
        await posted.promise
        await list.press('Escape')
        await expect(page).toHaveURL(/\/messages$/)
        // Closed for good: coming back before that would find the composer still sending.
        await expect(page.locator('.syna-composer')).toHaveCount(0)
        await list.getByRole('link', { name: /Marco Rossi/ }).click()
        await expect(editor).toHaveText('First outgoing draft')
        const removeFirstFile = page.getByRole('button', { name: 'Remove first-draft.txt' })
        await expect(removeFirstFile).toBeVisible()
        await removeFirstFile.click()
        await editor.fill('Replacement draft')
        await page.locator('.syna-composer input[type=file]').setInputFiles({
          name: 'replacement.txt',
          mimeType: 'text/plain',
          buffer: Buffer.from('a different pending upload'),
        })
        await expect.poll(() => savedDraft('Replacement draft', 'replacement.txt')).toBeTruthy()
        const delivered = page.waitForResponse(
          (response) =>
            response.url().endsWith('/messages') && response.request().method() === 'POST',
        )
        held.resolve()
        await (await delivered).finished()
        await page.evaluate(
          () =>
            new Promise<void>((resolve) =>
              requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
            ),
        )
        await list.press('Escape')
        await list.getByRole('link', { name: /Marco Rossi/ }).click()
        await expect(editor).toHaveText('Replacement draft')
        await expect(page.getByText('replacement.txt', { exact: true })).toBeVisible()
      } finally {
        held.resolve()
        await page.unroute(messages)
      }
    })

    const projects = await data<{ id: string }[]>(
      await owner.request.get(`/api/v1/workspaces/${acme.id}/projects`),
    )
    const welcome = await data<Conversation>(
      await owner.request.post(`/api/v1/projects/${projects[0]!.id}/channels`, {
        data: { name: 'welcome', level_rank: 0 },
      }),
    )
    await say(owner, welcome, 'Welcome channel preview')
    await page.goto('/messages')
    await expect(list.getByText('Acme / General', { exact: true })).toBeVisible()
    const invitation = await data<{ invites: { token: string }[] }>(
      await owner.request.post(`/api/v1/workspaces/${acme.id}/guests`, {
        data: { emails: [guest.email], conversation_ids: [welcome.id] },
      }),
    )
    const gina = await data<Person>(
      await visitor.request.post(`/api/v1/auth/invites/${invitation.invites[0]!.token}/accept`, {
        data: { name: guest.name, password },
      }),
    )
    for (const workspace of [acme, studio]) {
      const invitation = await data<{ token: string }>(
        await owner.request.post(`/api/v1/workspaces/${workspace.id}/invites`, {
          data: { email: 'select@example.com', role: 'editor', clearance_rank: 10 },
        }),
      )
      await data(
        await selectedPeer.request.post(`/api/v1/auth/invites/${invitation.token}/accept`, {
          data: workspace === acme ? { name: 'Selected Peer', password } : {},
        }),
      )
    }
    await list.getByRole('button', { name: 'New message' }).click()
    await compose.getByRole('combobox', { name: 'Filter by workspace' }).selectOption(studio.id)
    await compose.getByRole('option', { name: /Selected Peer/ }).click()
    const newDirect = page.waitForResponse(
      (response) => response.url().endsWith('/api/v1/global-messages/direct') && response.ok(),
    )
    await compose.getByRole('button', { name: 'Open conversation' }).click()
    const selectedThread = (await (await newDirect).json()).target
    expect(selectedThread.workspace_id).toBe(studio.id)
    const guestThread = await dm(owner, acme, gina)
    await say(owner, guestThread, 'Guest history stays readable')
    await page.goto(`/w/${studio.slug}/c/${guestThread.id}`)
    await expect(page).toHaveURL(new RegExp(`/messages/${guestThread.id}$`))
    await expect(page.getByText('In common: Acme', { exact: true })).toBeVisible()
    await expect(page.getByRole('main').getByText('Guest', { exact: true }).first()).toBeVisible()
    const guestPage = await visitor.newPage()
    await guestPage.goto(`/messages/${guestThread.id}`)
    await expect(guestPage.getByText('In common: Acme', { exact: true })).toBeVisible()
    const removed = await owner.request.delete(
      `/api/v1/workspaces/${acme.id}/members/${gina.user.id}`,
    )
    expect(removed.ok()).toBeTruthy()
    await expect(page.getByText(/conversation is read only/)).toBeVisible()
    await expect(
      page.getByRole('log').getByText('Guest history stays readable', { exact: true }),
    ).toBeVisible()
    await expect(page.locator('.syna-composer [contenteditable="true"]')).toHaveCount(0)
    const forbidden = await visitor.request.get(
      `/api/v1/global-messages/conversations/${guestThread.id}`,
    )
    expect([401, 404]).toContain(forbidden.status())
    await test.step('schedule send creates the same fallback workspace source as immediate send', async () => {
      const invite = await data<{ token: string }>(
        await owner.request.post(`/api/v1/workspaces/${studio.id}/invites`, {
          data: { email: guest.email, role: 'editor', clearance_rank: 10 },
        }),
      )
      await data(
        await visitor.request.post(`/api/v1/auth/invites/${invite.token}/accept`, { data: {} }),
      )
      await page.reload()
      await editor.fill('Schedule to the shared workspace')
      await page.getByRole('button', { name: 'Send later' }).click()
      await page.getByRole('menuitem', { name: 'In 30 minutes' }).click()
      await expect(page.getByText(/^Scheduled for /)).toBeVisible()
      const scheduled = await data<{ body: string }[]>(
        await owner.request.get(`/api/v1/workspaces/${studio.id}/scheduled-messages`),
      )
      expect(scheduled.map((row) => row.body)).toContain('Schedule to the shared workspace')
    })

    await test.step('a group restores a pre-upgrade text and file draft when someone is added', async () => {
      const { user: selected } = await data<Person>(
        await selectedPeer.request.get('/api/v1/auth/me'),
      )
      const group = await data<Conversation>(
        await owner.request.post(`/api/v1/workspaces/${studio.id}/direct-conversations`, {
          data: { user_ids: [marco.user.id, selected.id] },
        }),
      )
      await page.goto(`/messages/${group.id}?list=1`)
      await editor.fill('Group draft survives a participant change')
      await page.locator('.syna-composer input[type=file]').setInputFiles({
        name: 'group-draft.txt',
        mimeType: 'text/plain',
        buffer: Buffer.from('files belong to the group draft'),
      })
      await expect(page.getByRole('button', { name: 'Send', exact: true })).toBeEnabled()
      await expect
        .poll(() =>
          page.evaluate(() =>
            Object.entries(localStorage).some(
              ([key, value]) =>
                key.startsWith('syna.draft.') &&
                value.includes('Group draft survives a participant change') &&
                value.includes('group-draft.txt'),
            ),
          ),
        )
        .toBeTruthy()
      const originalParticipants = [ada.user.id, marco.user.id, selected.id].sort().join(',')
      const legacyKey = `syna.draft.direct:${ada.user.id}:${originalParticipants}`
      const [sourceKey, draft] = (await page.evaluate(() =>
        Object.entries(localStorage).find(
          ([key, value]) => key.startsWith('syna.draft.') && value.includes('group-draft.txt'),
        ),
      ))!
      await page.goto('/messages')
      await page.evaluate(
        ({ legacyKey, sourceKey, draft }) => {
          localStorage.setItem(legacyKey, draft)
          localStorage.removeItem(sourceKey)
        },
        { legacyKey, sourceKey, draft },
      )
      await data(
        await owner.request.put(`/api/v1/conversations/${group.id}/members/${gina.user.id}`, {
          data: { confirm_widening: true },
        }),
      )
      await page.goto(`/messages/${group.id}?list=1`)
      await expect(editor).toHaveText('Group draft survives a participant change')
      await expect(page.getByText('group-draft.txt', { exact: true })).toBeVisible()
    })

    await test.step('an unknown command action is removed when its composer unmounts', async () => {
      await page.goto(`/messages/${selectedThread.id}?list=1`)
      await editor.fill('/unknown-command keep this text')
      await editor.press('Enter')
      const action = page.getByRole('button', { name: 'Send it as a message' })
      await expect(action).toBeVisible()
      await list.press('Escape')
      await expect(page).toHaveURL(/\/messages$/)
      await list.locator(`a[href="/messages/${selectedThread.id}?list=1"]`).click()
      await expect(editor).toHaveText('/unknown-command keep this text')
      await expect(action).toHaveCount(0)
      await editor.press('Enter')
      await action.click()
      await expect(
        page.getByRole('log').getByText('/unknown-command keep this text', { exact: true }),
      ).toBeVisible()
    })

    await test.step('a delayed send lookup cannot restore a revoked workspace or message count', async () => {
      const memberPage = await member.newPage()
      await memberPage.goto(shareLink)
      const merge = memberPage.getByRole('region', { name: 'One thread with Ada Lovelace' })
      await expect(merge).toContainText('Acme')
      const memberComposer = memberPage.locator('.syna-composer')
      await memberComposer.locator('input[type=file]').setInputFiles({
        name: 'member-send.txt',
        mimeType: 'text/plain',
        buffer: Buffer.from('file uploaded in Studio'),
      })
      const send = memberComposer.getByRole('button', { name: 'Send', exact: true })
      await expect(send).toBeEnabled()
      const lookup = `**/api/v1/global-messages/conversations/${inStudio.id}`
      const messages = `${lookup}/messages`
      const held = gate()
      const captured = gate()
      const posting = gate()
      const allowPost = gate()
      let first = true
      await memberPage.route(lookup, async (route) => {
        if (!first) return route.continue()
        first = false
        const response = await route.fetch()
        expect((await response.json()).sources).toHaveLength(2)
        captured.resolve()
        await held.promise
        await route.fulfill({ response })
      })
      await memberPage.route(messages, async (route) => {
        if (route.request().method() !== 'POST') return route.continue()
        posting.resolve()
        await allowPost.promise
        await route.continue()
      })
      try {
        await send.click()
        await captured.promise
        const refreshed = memberPage.waitForResponse(
          async (response) =>
            response.url().endsWith(`/conversations/${inStudio.id}`) &&
            response.ok() &&
            (await response.json()).sources.length === 1,
        )
        expect(
          (
            await owner.request.delete(`/api/v1/workspaces/${acme.id}/members/${marco.user.id}`)
          ).ok(),
        ).toBeTruthy()
        await refreshed
        await expect(merge).toHaveCount(0)
        held.resolve()
        await posting.promise
        await expect(merge).toHaveCount(0)
        const sent = memberPage.waitForResponse(
          (response) =>
            response.url().endsWith(`/conversations/${inStudio.id}/messages`) &&
            response.request().method() === 'POST',
        )
        allowPost.resolve()
        expect((await sent).status()).toBe(201)
        await expect(
          memberPage.getByRole('log').getByText('Studio history', { exact: true }),
        ).toBeVisible()
      } finally {
        held.resolve()
        allowPost.resolve()
      }
    })
  } finally {
    await Promise.all([owner.close(), member.close(), visitor.close(), selectedPeer.close()])
  }
})
