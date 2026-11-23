import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Me, Workspace } from '@/api/hooks'
import { queryKeys } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import type { ShellPageValue } from '@/features/shell/WorkspaceContext'
import { WorkspacePagesSettingsPage } from '../PageDisplaySettings'
import { ProjectSettingsFrame } from './pages'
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
        children: [
          { path: 'w/:ws/general', element: <p>The general settings to change</p> },
          { path: 'w/:ws/access', element: <p>The access overview</p> },
          { path: 'w/:ws/pages', element: <WorkspacePagesSettingsPage /> },
          { path: 'w/:ws/p/:project', element: <ProjectSettingsFrame /> },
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
  return { asked, writes }
}

describe('a page of Settings the person cannot change', () => {
  beforeEach(async () => {
    sessionStorage.clear()
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('shows a member the rules that apply to them, read-only, with whom to ask', async () => {
    const { asked } = renderShell('/settings/w/acme/general', 'editor')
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

  it('saves a workspace page setting and shows the project defaults list', async () => {
    const { writes } = renderShell('/settings/w/acme/pages', 'admin')
    const user = userEvent.setup()
    const width = within(await screen.findByRole('radiogroup', { name: 'Width' }))
    expect(width.getByRole('radio', { name: 'Wide' })).toBeChecked()
    await user.click(width.getByRole('radio', { name: 'Narrow' }))
    expect(await width.findByRole('radio', { name: 'Narrow', checked: true })).toBeVisible()
    expect(writes).toEqual([{ page_display: { full_width: false } }])
    expect(await screen.findByRole('link', { name: /Handbook.*Width · Wide/ })).toHaveAttribute(
      'href',
      '/settings/w/acme/p/handbook#page-display',
    )
  })

  it('shows an editor the workspace and project defaults as read-only values', async () => {
    const { writes } = renderShell('/settings/w/acme/pages', 'editor')
    const user = userEvent.setup()
    expect(await screen.findByRole('heading', { name: 'Pages', level: 1 })).toBeVisible()
    expect(screen.getByText('Read only', { exact: true })).toBeVisible()
    expect(screen.queryByRole('radiogroup', { name: 'Width' })).not.toBeInTheDocument()
    await user.click(await screen.findByRole('link', { name: /Handbook.*Width · Wide/ }))
    const pages = within(await screen.findByRole('region', { name: 'Pages' }))
    expect(pages.getByText('Wide', { exact: true })).toBeVisible()
    expect(pages.getAllByText('Same as Acme · show', { exact: true })).toHaveLength(2)
    expect(pages.queryByRole('radiogroup')).not.toBeInTheDocument()
    expect(writes).toEqual([])
  })

  it('shows who decides a page a member may not open, without loading it', async () => {
    const { asked } = renderShell('/settings/w/acme/access', 'viewer')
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
    const { asked } = renderShell('/settings/w/acme/general', 'guest')
    expect(
      await screen.findByText('As a guest, you see only who decides the rules of Acme.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Ask/ })).not.toBeInTheDocument()
    expect(asked.some((path) => path.endsWith('/members') || path.endsWith('/rules'))).toBe(false)
  })
})
