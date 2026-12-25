import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Me, Workspace } from '@/api/hooks'
import { queryKeys } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import type { ShellPageValue } from '@/features/shell/WorkspaceContext'
import { ThemeProvider } from '@/lib/theme'
import { setSettingsQuery } from './memory'
import { SettingsShell } from './SettingsShell'

const members = [
  {
    user_id: 'u-ada',
    name: 'Ada Lovelace',
    email: 'ada@example.com',
    role: 'owner',
    status: 'active',
    account_active: true,
  },
  {
    user_id: 'u1',
    name: 'Kate Bell',
    email: 'kate@example.com',
    role: 'editor',
    status: 'active',
    account_active: true,
  },
]
const rules = {
  require_two_step: true,
  notification_text_limit: 'summary',
  external_processing_max_rank: null,
  index_direct_messages: true,
  calls: 'off',
  custom_emoji: 'everyone',
  public_links: 'off',
  guests: 'admins',
  models: [],
}

function renderShell(path: string, role: Workspace['role']) {
  const acme = {
    id: 'w1',
    slug: 'acme',
    name: 'Acme',
    role,
    kind: 'company',
    icon: null,
    page_display: { full_width: true, show_subpages: true, show_backlinks: true },
  } as Workspace
  const handbook = {
    id: 'p1',
    workspace_id: acme.id,
    name: 'Handbook',
    slug: 'handbook',
    visibility: 'workspace',
    default_level_rank: 0,
    fact_review_mode: 'auto',
    is_default: false,
    role,
    page_display: { full_width: true, show_subpages: null, show_backlinks: null },
  }
  const asked: string[] = []
  const writes: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const request = input as Request
      const url = new URL(request.url)
      asked.push(url.pathname)
      let body: unknown = []
      if (request.method === 'PATCH') {
        const patch = await request.json()
        writes.push(patch)
        body = { ...acme, page_display: { ...acme.page_display, ...patch.page_display } }
      } else if (url.pathname.endsWith('/members')) {
        body = members
      } else if (url.pathname.endsWith('/rules')) {
        body = rules
      } else if (url.pathname.endsWith('/projects')) {
        body = [handbook]
      } else if (url.pathname.endsWith('/instance')) {
        body = { capabilities: [], page_layout: 'stacked' }
      } else if (url.pathname.endsWith('/page-display-overrides')) {
        body = { total: 0, pages: [] }
      }
      return new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, {
    user: { id: 'u1', name: 'Kate Bell', email: 'kate@example.com', is_instance_admin: false },
    workspaces: [acme],
  } as unknown as Me)
  const shell = {
    workspace: acme,
    setTitle: () => {},
    topBarSlots: { level: null, presence: null, actions: null },
  } as ShellPageValue
  const router = createMemoryRouter(
    [
      {
        path: '/settings',
        element: <SettingsShell />,
        children: [{ path: '*', element: null }],
      },
    ],
    { initialEntries: [path] },
  )
  render(
    <QueryClientProvider client={client}>
      <ShellPageContext.Provider value={shell}>
        <ThemeProvider>
          <TooltipProvider>
            <RouterProvider router={router} />
          </TooltipProvider>
        </ThemeProvider>
      </ShellPageContext.Provider>
    </QueryClientProvider>,
  )
  return { asked }
}

describe('the pages of Settings', () => {
  beforeEach(async () => {
    sessionStorage.clear()
    setSettingsQuery('')
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('shows a member the settings that apply to them, with who decides and whom to ask', async () => {
    const { asked } = renderShell('/settings/w/acme/p/handbook', 'editor')
    expect(await screen.findByRole('heading', { name: 'Handbook', level: 1 })).toBeVisible()
    expect(await screen.findByRole('button', { name: 'Ask Ada' })).toBeVisible()
    expect(screen.getByText('Open to the workspace')).toBeVisible()
    // Read, not opened: no line is a button, and the rare ones are only counted.
    expect(screen.queryByRole('button', { name: /^Name/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /^Advanced/ })).toBeNull()
    expect(
      screen.getByText(/more settings are only for the people who manage the project/),
    ).toBeVisible()
    expect(asked.some((path) => /\/(access|agent-guide)$/.test(path))).toBe(false)
  })

  it('names who opens a page a member may not, without loading it', async () => {
    const { asked } = renderShell('/settings/w/acme/activity', 'viewer')
    expect(await screen.findByText('Only Ada, who manages Acme, can open this page.')).toBeVisible()
    expect(asked.some((path) => path.endsWith('/audit') || path.endsWith('/activity'))).toBe(false)
  })

  it('shows a guest only who decides, and nothing of the members', async () => {
    const { asked } = renderShell('/settings/w/acme/general', 'guest')
    expect(await screen.findByText(/manage Acme/)).toBeVisible()
    expect(screen.queryByRole('button', { name: /^Ask/ })).toBeNull()
    expect(asked.some((path) => path.endsWith('/members') || path.endsWith('/rules'))).toBe(false)
  })

  it('puts the lines found in place of the page, and closes the search with a new page', async () => {
    renderShell('/settings/w/acme/p/handbook', 'editor')
    await screen.findByRole('heading', { name: 'Handbook', level: 1 })
    act(() => setSettingsQuery('theme'))
    expect(await screen.findByRole('heading', { name: /with “theme”/, level: 1 })).toBeVisible()
    expect(await screen.findByRole('button', { name: /^Theme/ })).toBeVisible()
    act(() => setSettingsQuery('nothing like this'))
    expect(await screen.findByText(/Nothing with “nothing like this”/)).toBeVisible()
  })
})
