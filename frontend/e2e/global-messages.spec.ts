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
  await data(
    await context.request.post(`/api/v1/conversations/${conversation.id}/messages`, {
      data: { body },
    }),
  )
}

test('global Messages keeps the selected workspace, merges history and respects guest access', async ({
  browser,
}) => {
  const owner = await browser.newContext()
  const member = await browser.newContext()
  const visitor = await browser.newContext()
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
    await say(member, inStudio, 'Studio history')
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
    await say(member, inAcme, 'Acme history')
    await expect(sidebar.getByRole('link', { name: /Marco Rossi/ })).toBeVisible()
    await sidebar.getByRole('link', { name: /Marco Rossi/ }).click()
    await expect(list).toHaveCount(0)
    await expect(page.getByRole('log').getByText('Studio history', { exact: true })).toBeVisible()
    await expect(page.getByText('Acme history', { exact: true })).toBeVisible()
    await expect(page.getByText('From Studio', { exact: true })).toBeVisible()
    await expect(page.getByText(/are now one thread/)).toBeVisible()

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

    const projects = await data<{ id: string }[]>(
      await owner.request.get(`/api/v1/workspaces/${acme.id}/projects`),
    )
    const welcome = await data<Conversation>(
      await owner.request.post(`/api/v1/projects/${projects[0]!.id}/channels`, {
        data: { name: 'welcome', level_rank: 0 },
      }),
    )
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
  } finally {
    await Promise.all([owner.close(), member.close(), visitor.close()])
  }
})
