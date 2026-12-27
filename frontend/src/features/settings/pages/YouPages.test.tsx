import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ComponentType } from 'react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Me, Workspace } from '@/api/hooks'
import { queryKeys } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import AppsPage from './AppsPage'
import NotificationsPage from './NotificationsPage'
import SecurityPage from './SecurityPage'

const workspace = {
  id: 'w1',
  slug: 'acme',
  name: 'Acme',
  kind: 'company',
  role: 'editor',
  clearance_rank: 10,
} as Workspace

const project = (id: string, name: string) => ({
  id,
  workspace_id: 'w1',
  name,
  slug: id,
  role: 'editor',
  default_level_rank: 0,
})
const token = {
  id: 't1',
  name: 'Laptop agent',
  automations: 2,
  created_at: '2026-01-01T00:00:00Z',
  expires_at: null,
  include_conversations: false,
  last_mcp_client: null,
  last_used_at: null,
  max_level_rank: 0,
  mcp_calls: 3,
  oauth: false,
  project_ids: ['p1'],
  read_only: true,
  suffix: 'abcd',
  workspace_id: 'w1',
}
const settings = {
  briefing_enabled: true,
  briefing_hidden_projects: [],
  email_available: true,
  email_delay_minutes: 30,
  email_enabled: true,
  keywords: ['Rossi'],
  message_text: null,
  paused_until: null,
  push_available: false,
  push_enabled: false,
  quiet_from: null,
  quiet_until: null,
  time_zone: 'Europe/Rome',
}

const ANSWERS: Record<string, unknown> = {
  '/api/v1/workspaces/w1/projects': [project('p1', 'Studio'), project('p2', 'Design')],
  '/api/v1/workspaces/w1/levels': [
    { id: 'l0', name: 'Open', rank: 0, color: '#111111' },
    { id: 'l1', name: 'Team', rank: 10, color: '#222222' },
    { id: 'l2', name: 'Secret', rank: 30, color: '#333333' },
  ],
  '/api/v1/auth/tokens': [token],
  '/api/v1/auth/two-step': { enabled: false, recovery_codes_left: 0 },
  '/api/v1/mcp/client-config': { enabled: true, url: 'https://syna.example.com/mcp' },
  '/api/v1/mcp/activity': {
    items: [],
    next_cursor: null,
    weekly_writes: { t1: 4 },
    revoked_tokens: [],
  },
  '/api/v1/capture/address': { enabled: false, address: null, last_used_at: null },
  '/api/v1/notifications/settings': settings,
}

function show(Page: ComponentType, path: string, answers: Record<string, unknown> = {}) {
  const sent: { method: string; path: string; body: unknown }[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    const { pathname, search } = new URL(request.url)
    if (request.method !== 'GET') {
      const text = await request.text()
      const body = text ? JSON.parse(text) : null
      sent.push({ method: request.method, path: pathname + search, body })
      if (pathname.endsWith('/auth/tokens'))
        return Response.json({ ...token, ...body, id: 't2', token: 'syna_pat_secret' })
      if (request.method === 'DELETE') return new Response(null, { status: 204 })
      return Response.json({ ...settings, ...body })
    }
    return Response.json({ ...ANSWERS, ...answers }[pathname] ?? [])
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryDefaults(queryKeys.me, { staleTime: Infinity })
  client.setQueryData<Me>(queryKeys.me, {
    user: { id: 'ada', name: 'Ada', two_step_enabled: false, has_password: true },
    workspaces: [workspace],
    workspaces_requiring_two_step: [],
  } as unknown as Me)
  const router = createMemoryRouter(
    [
      {
        path: '*',
        element: (
          <ShellPageContext.Provider value={{ workspace } as never}>
            <Page />
          </ShellPageContext.Provider>
        ),
      },
    ],
    { initialEntries: [path] },
  )
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <Toaster>
          <RouterProvider router={router} />
        </Toaster>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return { sent, router }
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('saves a notification setting by itself and takes the step back', async () => {
  const user = userEvent.setup()
  const { sent } = show(NotificationsPage, '/settings/you/notifications')
  await user.click(await screen.findByRole('button', { name: /By email.*half an hour/i }))
  await user.click(screen.getByRole('radio', { name: 'Never' }))
  await user.click(await screen.findByRole('button', { name: 'Undo' }))
  await waitFor(() =>
    expect(sent.map((one) => one.body)).toEqual([
      { email_enabled: false },
      { email_enabled: true, email_delay_minutes: 30 },
    ]),
  )
})

it('adds and removes the words that notify', async () => {
  const user = userEvent.setup()
  const { sent } = show(NotificationsPage, '/settings/you/notifications')
  await user.click(await screen.findByRole('button', { name: /Words you follow.*Rossi/ }))
  const field = screen.getByRole('textbox', { name: 'Add a word or a phrase' })
  await user.type(field, 'x{Enter}')
  expect(screen.getByText(/Between 2 and 60 characters/)).toBeVisible()
  await user.clear(field)
  await user.type(field, ' price   list {Enter}')
  await waitFor(() => expect(sent.at(-1)?.body).toEqual({ keywords: ['Rossi', 'price list'] }))
  await user.click(await screen.findByRole('button', { name: 'Stop following “Rossi”' }))
  await waitFor(() => expect(sent.at(-1)?.body).toMatchObject({ keywords: expect.any(Array) }))
  expect((sent.at(-1)?.body as { keywords: string[] }).keywords).not.toContain('Rossi')
})

it('opens the code from the phone only when the address asks for it', async () => {
  show(SecurityPage, '/settings/you/security?setup=1&next=%2Fw%2Facme')
  expect(await screen.findByRole('dialog')).toBeInTheDocument()
  cleanup()
  show(SecurityPage, '/settings/you/security')
  expect(await screen.findByRole('button', { name: /Code from your phone/ })).toBeInTheDocument()
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('says what an app reaches and disconnects it, with what it set going', async () => {
  const user = userEvent.setup()
  const { sent } = show(AppsPage, '/settings/you/tokens')
  await user.click(
    await screen.findByRole('button', {
      name: /Laptop agent.*Reads only in Studio, up to Open/,
    }),
  )
  expect(screen.getByText('4 changes')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Disconnect' }))
  const dialog = screen.getByRole('dialog', { name: 'Disconnect Laptop agent?' })
  expect(dialog).toHaveTextContent('It set up 2 automations')
  await user.click(within(dialog).getByRole('checkbox', { name: 'Stop those too' }))
  await user.click(within(dialog).getByRole('button', { name: 'Disconnect' }))
  await waitFor(() =>
    expect(sent).toEqual([
      { method: 'DELETE', path: '/api/v1/auth/tokens/t1?stop_automations=true', body: null },
    ]),
  )
})

it('makes a key by hand, saying all along what it will reach', async () => {
  const user = userEvent.setup()
  const { sent } = show(AppsPage, '/settings/you/tokens?open=you.newKey')
  await user.click(await screen.findByRole('button', { name: 'Make' }))
  const dialog = screen.getByRole('dialog', { name: 'Make a key' })
  expect(dialog).toHaveTextContent('It will read in all your workspaces.')
  await user.selectOptions(within(dialog).getByLabelText('In which workspace'), 'w1')
  // Never above the person's own level.
  await within(dialog).findByRole('radio', { name: 'Team' })
  expect(within(dialog).queryByRole('radio', { name: 'Secret' })).toBeNull()
  await user.click(within(dialog).getByRole('radio', { name: 'Only some' }))
  expect(dialog).toHaveTextContent('For now it will read nothing.')
  await user.type(within(dialog).getByLabelText('Where you will use it'), 'Script')
  await user.click(within(dialog).getByRole('button', { name: 'Make the key' }))
  expect(within(dialog).getByRole('alert')).toHaveTextContent('Pick at least one project')
  expect(sent).toEqual([])

  await user.click(within(dialog).getByRole('checkbox', { name: 'Design' }))
  expect(dialog).toHaveTextContent('It will read only in Design.')
  await user.click(within(dialog).getByRole('button', { name: 'Make the key' }))
  expect(await screen.findByLabelText('The key')).toHaveValue('syna_pat_secret')
  expect(sent[0]?.body).toEqual({
    name: 'Script',
    workspace_id: 'w1',
    read_only: true,
    include_conversations: false,
    project_ids: ['p2'],
    max_level_rank: null,
    expires_at: expect.any(String),
  })
})

it('opens the connection from its address, with the assistant asked for, and closes on the page', async () => {
  const user = userEvent.setup()
  const { router } = show(AppsPage, '/settings/you/tokens/connect?client=cursor&workspace=acme')
  const dialog = await screen.findByRole('dialog', { name: 'Connect an assistant' })
  expect(await within(dialog).findByRole('radio', { name: /Cursor/ })).toBeChecked()
  expect(dialog).toHaveTextContent('Reads in Acme, for 90 days.')
  // Nothing to check, and nothing to copy, before there is a key.
  expect(within(dialog).queryByRole('button', { name: 'Done, check it' })).toBeNull()
  await user.click(within(dialog).getByRole('button', { name: 'Make the key' }))
  expect(await within(dialog).findByText(/Bearer syna_pat_secret/)).toBeInTheDocument()
  expect(within(dialog).getByRole('button', { name: 'Done, check it' })).toBeVisible()
  await user.click(within(dialog).getByRole('button', { name: 'Close' }))
  expect(router.state.location.pathname).toBe('/settings/you/tokens')
  expect(router.state.location.search).toBe('')
})

it('starts from Claude on the computer when the server cannot be reached from the web', async () => {
  show(AppsPage, '/settings/you/tokens/connect', {
    '/api/v1/mcp/client-config': { enabled: true, url: 'http://localhost:8000/mcp' },
  })
  expect(await screen.findByText('Add it to Claude on your computer')).toBeInTheDocument()
})

it('asks to approve Claude Code when the terminal opens the page', async () => {
  const request = `${'a'.repeat(43)}.${'0123456789abcdef'.repeat(4)}`
  show(AppsPage, `/settings/you/tokens/connect?client=claude-code#approve=${request}`)
  const dialog = await screen.findByRole('dialog', { name: 'Connect Claude Code?' })
  expect(dialog).toHaveTextContent('0123456789AB')
})

it('says in one sentence that the server for assistants is off', async () => {
  show(AppsPage, '/settings/you/tokens', {
    '/api/v1/mcp/client-config': { enabled: false, url: '' },
    '/api/v1/auth/tokens': [],
  })
  expect(await screen.findByText(/turned the connection for assistants off/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Connect' })).toBeNull()
  // Only who runs the server gets the way there.
  expect(screen.queryByRole('link', { name: 'Go to AI and agents' })).toBeNull()
})

const plan = { blockers: [], deleted_workspaces: ['Ada'], left_workspaces: ['Acme'] }

it('deletes the account after the password, saying what goes and what stays', async () => {
  const user = userEvent.setup()
  const { sent } = show(SecurityPage, '/settings/you/security?delete=1', {
    '/api/v1/auth/me/deletion': plan,
  })
  const dialog = await screen.findByRole('dialog')
  expect(await within(dialog).findByText(/The workspace “Ada” goes/)).toBeVisible()
  expect(within(dialog).getByText(/signed “Deleted account”/)).toBeVisible()
  await user.click(within(dialog).getByRole('button', { name: 'Delete my account' }))
  expect(sent).toEqual([])
  await user.type(within(dialog).getByLabelText(/Your password/), 'secret')
  await user.click(within(dialog).getByRole('button', { name: 'Delete my account' }))
  await waitFor(() =>
    expect(sent).toEqual([
      { method: 'POST', path: '/api/v1/auth/me/deletion', body: { password: 'secret' } },
    ]),
  )
})

it('says why an account cannot be deleted yet', async () => {
  show(SecurityPage, '/settings/you/security?delete=1', {
    '/api/v1/auth/me/deletion': {
      ...plan,
      blockers: [{ reason: 'last_owner', workspace: 'Acme' }],
    },
  })
  expect(await screen.findByText(/You are the only owner of “Acme”/)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Delete my account' })).toBeNull()
})

it('lists the blocked people and takes a block away', async () => {
  const user = userEvent.setup()
  const { sent } = show(SecurityPage, '/settings/you/security', {
    '/api/v1/me/blocks': [
      { user_id: 'ugo', name: 'Ugo', avatar_url: null, blocked_at: '2026-12-01T10:00:00Z' },
    ],
  })
  await user.click(await screen.findByRole('button', { name: /Blocked people.*Ugo/ }))
  await user.click(screen.getByRole('button', { name: 'Unblock Ugo' }))
  await waitFor(() =>
    expect(sent).toEqual([{ method: 'DELETE', path: '/api/v1/me/blocks/ugo', body: null }]),
  )
})
