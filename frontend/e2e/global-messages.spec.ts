import { expect, test } from '@playwright/test'
import type { APIResponse, BrowserContext } from '@playwright/test'

const password = 'global-messages-test'
const peer = { email: 'marco@example.com', name: 'Marco Rossi', password }
const guest = { email: 'guest@example.com', name: 'Gina Guest', password }

async function data<T>(response: APIResponse): Promise<T> {
  expect(response.ok(), response.url()).toBeTruthy()
  return response.json() as Promise<T>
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
  test.setTimeout(90_000)
  const owner = await browser.newContext()
  const member = await browser.newContext()
  const visitor = await browser.newContext()
  const selectedPeer = await browser.newContext()
  try {
    const ada = await data<Person>(
      await owner.request.post('/api/v1/auth/setup', {
        data: {
          setup_token: 'e2e-setup-token',
          email: 'ada@example.com',
          name: 'Ada Lovelace',
          password,
        },
      }),
    )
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

    await page.getByRole('heading', { name: 'Marco Rossi' }).getByRole('button').hover()
    const profileButton = page
      .getByRole('button', { name: 'Profile', exact: true })
      .filter({ hasText: 'Profile' })
    await expect(profileButton).toBeVisible()
    await expect(page.getByText('Workspaces in common', { exact: true })).toBeVisible()
    await profileButton.click()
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
    await expect(page.getByText('New activity changes destination', { exact: true })).toBeVisible()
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
    await expect(list.getByText('Acme · General', { exact: true })).toBeVisible()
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
    expect((await (await newDirect).json()).target.workspace_id).toBe(studio.id)
    const guestThread = await dm(owner, acme, gina)
    await say(owner, guestThread, 'Guest history stays readable')
    await page.goto(`/w/${studio.slug}/c/${guestThread.id}`)
    await expect(page).toHaveURL(new RegExp(`/messages/${guestThread.id}$`))
    await expect(page.getByText('In common: Acme · Guest')).toBeVisible()
    const guestPage = await visitor.newPage()
    await guestPage.goto(`/messages/${guestThread.id}`)
    await expect(guestPage.getByText('In common: Acme', { exact: true })).toBeVisible()
    const removed = await owner.request.delete(
      `/api/v1/workspaces/${acme.id}/members/${gina.user.id}`,
    )
    expect(removed.ok()).toBeTruthy()
    await expect(page.getByText(/conversation is read only/)).toBeVisible()
    await expect(page.getByText('Guest history stays readable', { exact: true })).toBeVisible()
    await expect(page.locator('.syna-composer [contenteditable="true"]')).toHaveCount(0)
    const forbidden = await visitor.request.get(
      `/api/v1/global-messages/conversations/${guestThread.id}`,
    )
    expect([401, 404]).toContain(forbidden.status())
    expect(
      (await owner.request.delete(`/api/v1/workspaces/${acme.id}/members/${marco.user.id}`)).ok(),
    ).toBeTruthy()
    const memberPage = await member.newPage()
    await memberPage.goto(shareLink)
    await expect(
      memberPage.getByRole('log').getByText('Studio history', { exact: true }),
    ).toBeVisible()
  } finally {
    await Promise.all([owner.close(), member.close(), visitor.close(), selectedPeer.close()])
  }
})
