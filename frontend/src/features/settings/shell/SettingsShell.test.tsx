import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Me, Workspace } from '@/api/hooks'
import { queryKeys } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import type { ShellPageValue } from '@/features/shell/WorkspaceContext'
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
  } as Workspace
  const asked: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>().mockImplementation((input) => {
      const url = new URL((input as Request).url)
      asked.push(url.pathname)
      const body = url.pathname.endsWith('/members')
        ? members
        : url.pathname.endsWith('/rules')
          ? rules
          : []
      return Promise.resolve(
        new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } }),
      )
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
        children: [
          { path: 'w/:ws/general', element: <p>The general settings to change</p> },
          { path: 'w/:ws/access', element: <p>The access overview</p> },
        ],
      },
    ],
    { initialEntries: [path] },
  )
  render(
    <QueryClientProvider client={client}>
      <ShellPageContext.Provider value={shell}>
        <TooltipProvider>
          <RouterProvider router={router} />
        </TooltipProvider>
      </ShellPageContext.Provider>
    </QueryClientProvider>,
  )
  return asked
}

describe('a page of Settings the person cannot change', () => {
  beforeEach(async () => {
    sessionStorage.clear()
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('shows a member the rules that apply to them, read-only, with whom to ask', async () => {
    const asked = renderShell('/settings/w/acme/general', 'editor')
    expect(
      await screen.findByText('You can see these settings, not change them.'),
    ).toBeInTheDocument()
    expect(await screen.findByText('Required')).toBeInTheDocument()
    expect(screen.getByText('Only a summary')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Ask Ada' })).toBeInTheDocument()
    expect(screen.queryByText('The general settings to change')).not.toBeInTheDocument()
    // Only what members may read: never the admins' settings.
    expect(asked).toContain('/api/v1/workspaces/w1/rules')
    expect(asked).not.toContain('/api/v1/workspaces/w1/settings')
  })

  it('shows who decides a page a member may not open, without loading it', async () => {
    const asked = renderShell('/settings/w/acme/access', 'viewer')
    expect(
      await screen.findByText('Only the owners and admins of Acme open this page.'),
    ).toBeInTheDocument()
    expect(
      await screen.findByText(/Ada Lovelace, who manages Acme, changes it/, { selector: 'span' }),
    ).toBeInTheDocument()
    expect(screen.queryByText('The access overview')).not.toBeInTheDocument()
    expect(asked.some((path) => path.endsWith('/access'))).toBe(false)
  })

  it('opens the page itself for an owner, with who it applies to', async () => {
    renderShell('/settings/w/acme/access', 'owner')
    expect(await screen.findByText('The access overview')).toBeInTheDocument()
    expect(screen.queryByText(/You can see these settings/)).not.toBeInTheDocument()
  })

  it('shows a guest only who decides, and nothing of the members', async () => {
    const asked = renderShell('/settings/w/acme/general', 'guest')
    expect(
      await screen.findByText('As a guest, you see only who decides the rules of Acme.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Ask/ })).not.toBeInTheDocument()
    expect(asked.some((path) => path.endsWith('/members') || path.endsWith('/rules'))).toBe(false)
  })
})
