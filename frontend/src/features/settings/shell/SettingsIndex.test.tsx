import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider, useLocation } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Me, Project, Workspace } from '@/api/hooks'
import { queryKeys } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { focusSettingsSearch, setSettingsQuery } from './memory'
import { SettingsSidebar } from './SettingsIndex'

function workspace(
  slug: string,
  name: string,
  role: Workspace['role'],
  kind: Workspace['kind'] = 'company',
) {
  return {
    id: `id-${slug}`,
    slug,
    name,
    role,
    kind,
    icon: null,
    duties: [] as string[],
  } as Workspace
}

const acme = workspace('acme', 'Acme', 'editor')
const north = workspace('north', 'North', 'owner')
const projects: Project[] = [
  { id: 'p1', slug: 'launch', name: 'Launch plan', role: 'admin', icon: null },
  { id: 'p2', slug: 'atlas', name: 'Atlas', role: 'editor', icon: null },
  { id: 'p3', slug: 'lab', name: 'Launch lab', role: 'viewer', icon: null },
] as Project[]

function me(instanceAdmin = false): Me {
  return {
    user: {
      id: 'u1',
      name: 'Kate Bell',
      email: 'kate@example.com',
      is_instance_admin: instanceAdmin,
    },
    workspaces: [acme, north],
  } as unknown as Me
}

function Where() {
  return <output data-testid="where">{useLocation().pathname}</output>
}

function renderIndex(path: string, instanceAdmin = false, agents: object[] = []) {
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>().mockImplementation((input) => {
      const url = new URL((input as Request).url)
      const body = url.pathname.endsWith('/projects')
        ? projects
        : url.pathname.endsWith('/agents')
          ? { agents, can_manage: false, unavailable: null }
          : url.pathname.endsWith('/instance')
            ? { capabilities: [] }
            : []
      return Promise.resolve(
        new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } }),
      )
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, me(instanceAdmin))
  const router = createMemoryRouter(
    [
      {
        path: '*',
        element: (
          <TooltipProvider>
            <SettingsSidebar appWorkspace={acme} />
            <Where />
          </TooltipProvider>
        ),
      },
    ],
    { initialEntries: [path] },
  )
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return screen.getByRole('navigation', { name: 'Settings index' })
}

describe('the index of Settings', () => {
  beforeEach(async () => {
    localStorage.clear()
    sessionStorage.clear()
    setSettingsQuery('')
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('puts the cursor in the search asked for before the index was on screen', async () => {
    focusSettingsSearch()
    renderIndex('/settings/you/profile')
    expect(await screen.findByRole('searchbox', { name: 'Search settings' })).toHaveFocus()
  })

  it('groups the settings by who they apply to, the server only for who runs it', () => {
    const index = renderIndex('/settings/you/profile')
    expect(within(index).getByRole('heading', { name: 'You' })).toBeInTheDocument()
    expect(within(index).getAllByRole('link')).toHaveLength(11)
    expect(within(index).queryByRole('heading', { name: 'Administration' })).toBeNull()
    expect(within(index).getByRole('link', { name: 'Profile and appearance' })).toHaveAttribute(
      'aria-current',
      'page',
    )
  })

  it('shows the server to who runs it', () => {
    const index = renderIndex('/settings/server/agents', true)
    expect(within(index).getByRole('heading', { name: 'Administration' })).toBeInTheDocument()
    expect(within(index).getAllByRole('link')).toHaveLength(17)
    expect(within(index).getByRole('link', { name: 'AI and agents' })).toHaveAttribute(
      'aria-current',
      'page',
    )
  })

  it('shows the agents to who only reads them when there are some', async () => {
    const index = renderIndex('/settings/w/acme/general', false, [{ id: 'a1' }])
    expect(await within(index).findByRole('link', { name: 'Agents' })).toBeInTheDocument()
  })

  it('changes workspace and keeps the page', async () => {
    const user = userEvent.setup()
    const index = renderIndex('/settings/w/acme/people')
    await user.click(within(index).getByRole('button', { name: /Acme/ }))
    await user.click(await screen.findByRole('menuitem', { name: /^North/ }))
    expect(screen.getByTestId('where')).toHaveTextContent('/settings/w/north/people')
    expect(within(index).getByRole('button', { name: /North/ })).toBeInTheDocument()
  })

  it('folds the projects of the workspace in one row', async () => {
    const user = userEvent.setup()
    const index = renderIndex('/settings/w/acme/general')
    const row = await within(index).findByRole('button', { name: /^Projects/ })
    expect(row).toHaveAttribute('aria-expanded', 'false')
    expect(within(index).queryByRole('link', { name: 'Atlas' })).toBeNull()
    await user.click(row)
    await user.click(within(index).getByRole('link', { name: 'Atlas' }))
    expect(screen.getByTestId('where')).toHaveTextContent('/settings/w/acme/p/atlas')
    await user.click(within(index).getByRole('link', { name: 'General' }))
    expect(row).toHaveAttribute('aria-expanded', 'true')
  })

  it('opens the projects on the one on screen', async () => {
    const index = renderIndex('/settings/w/acme/p/launch')
    expect(await within(index).findByRole('link', { name: 'Launch plan' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(within(index).getByRole('link', { name: 'Atlas' })).not.toHaveAttribute('aria-current')
  })

  it('marks the pages the person may not open', () => {
    const index = renderIndex('/settings/w/acme/general')
    const locked = (name: RegExp) =>
      within(within(index).getByRole('link', { name })).queryByRole('img', {
        name: 'Decided by the people who manage it',
      })
    expect(locked(/^Activity/)).toBeInTheDocument()
    expect(locked(/^General/)).toBeNull()
    expect(locked(/^People/)).toBeNull()
  })

  it('fades what the search does not find', async () => {
    const user = userEvent.setup()
    const index = renderIndex('/settings/you/profile')
    await user.type(screen.getByRole('searchbox', { name: 'Search settings' }), 'password')
    const link = (name: string) => within(index).getByRole('link', { name })
    await vi.waitFor(() => expect(link('Notifications')).toHaveClass('opacity-45'))
    expect(link('Security')).not.toHaveClass('opacity-45')
  })
})
