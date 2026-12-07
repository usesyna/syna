import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { Workspace } from '@/api/hooks'
import { InstanceSourcesPage } from '@/features/admin/InstanceSourcesPage'
import { AllProjectsLayout } from '@/features/projects/AllProjectsLayout'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { sourceKeys } from './api'
import type { Connection } from './api'
import { SortNotice } from './SortNotice'
import { SourcesPage } from './SourcesPage'

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

const north = { id: 'n', slug: 'north', name: 'North', kind: 'company', role: 'admin' } as Workspace
const south = {
  id: 's',
  slug: 'south',
  name: 'South',
  kind: 'company',
  role: 'editor',
} as Workspace

function connection(id: string, scope: Connection['scope'], workspace = north): Connection {
  return {
    id,
    name: `Source ${id}`,
    connector: 'github',
    connector_name: 'GitHub',
    capabilities: ['pull'],
    scope,
    state: 'active',
    workspace_id: workspace.id,
    project_id: null,
    level_rank: null,
    private: false,
    owner_id: 'other',
    health: {
      running: false,
      last_success_at: '2026-12-01T10:00:00Z',
      next_sync_at: null,
      consecutive_failures: 0,
      problem: null,
      item_count: 3,
      sentence: '',
      sentence_code: '',
      sentence_params: {},
    },
  } as unknown as Connection
}

function mount(
  ui: ReactNode,
  {
    api,
    admin = true,
    all = false,
    at = '/',
    seed,
  }: {
    api: Record<string, unknown>
    admin?: boolean
    all?: boolean
    at?: string
    seed?: (client: QueryClient) => void
  },
) {
  const fetch = vi.fn(async (request: Request) => {
    const path = new URL(request.url).pathname.replace('/api/v1', '')
    return Response.json(path in api ? api[path] : [])
  })
  vi.stubGlobal('fetch', fetch)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, {
    user: { id: 'ada', name: 'Ada', is_instance_admin: admin },
    workspaces: [north, south],
  })
  seed?.(client)
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[at]}>
        <ShellPageContext.Provider
          value={{
            workspace: north,
            allWorkspaces: all,
            setTitle: () => {},
            topBarSlots: { actions: null, level: null, presence: null },
          }}
        >
          <TooltipProvider>
            <Toaster>{ui}</Toaster>
          </TooltipProvider>
        </ShellPageContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return fetch
}

const counts = (rows: [string, string, number][]) => ({
  items: rows.map(([workspace_id, connection_id, count]) => ({
    workspace_id,
    connection_id,
    count,
  })),
  rules: [],
})

it('lists the instance sources with their fallback, rules and what waits to be sorted', async () => {
  mount(<InstanceSourcesPage />, {
    api: {
      '/instance/connections': [connection('a', 'instance')],
      '/me/inbox/routing/counts': counts([['s', 'a', 4]]),
      '/connections/a/routing-rules': [{ id: 'r1' }, { id: 'r2' }],
    },
  })
  const name = await screen.findByRole('link', { name: 'Source a' })
  expect(name).toHaveAttribute('href', '/w/north/sources/a')
  expect(await screen.findByText(/Falls back to North · 2 rules/)).toBeVisible()
  expect(await screen.findByRole('link', { name: '4 to sort' })).toHaveAttribute(
    'href',
    '/w/north/sources/a?tab=unrouted',
  )
})

it('offers to connect the first instance source, with the whole instance chosen', async () => {
  mount(<InstanceSourcesPage />, { api: { '/instance/connections': [] } })
  expect(await screen.findByText('No source serves the whole instance yet')).toBeVisible()
  expect(screen.getByRole('link', { name: 'Connect a source' })).toHaveAttribute(
    'href',
    '/w/north/sources/new?scope=instance',
  )
})

it('shows the tabs of All projects with every workspace in the sidebar', async () => {
  mount(
    <Routes>
      <Route path="/w/:workspace" element={<AllProjectsLayout />}>
        <Route path="projects" element={<p>directory</p>} />
      </Route>
    </Routes>,
    {
      api: { '/me/inbox/routing/counts': counts([['n', 'b', 2]]) },
      all: true,
      at: '/w/north/projects',
    },
  )
  const tabs = screen.getByRole('navigation')
  expect(within(tabs).getByRole('link', { name: 'Overview' })).toHaveAttribute(
    'href',
    '/w/north/projects',
  )
  expect(within(tabs).getByRole('link', { name: /^Sources/ })).toHaveAttribute(
    'href',
    '/w/north/sources',
  )
  expect(screen.getByText('directory')).toBeVisible()
})

it('lists the sources of every workspace, those of the instance first', async () => {
  mount(<SourcesPage />, {
    all: true,
    api: {
      '/instance/connections': [connection('a', 'instance')],
      '/workspaces/n/connections': [connection('a', 'instance'), connection('b', 'shared')],
      '/workspaces/s/connections': [connection('c', 'shared', south)],
    },
  })
  const instance = await screen.findByRole('heading', { name: 'Whole instance' })
  const northGroup = await screen.findByRole('region', { name: 'North' })
  const southGroup = screen.getByRole('region', { name: 'South' })
  expect(instance.compareDocumentPosition(northGroup)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
  // An instance source is listed once, above the workspaces.
  expect(screen.getAllByRole('link', { name: 'Source a' })).toHaveLength(1)
  expect(within(northGroup).getByRole('link', { name: 'Source b' })).toHaveAttribute(
    'href',
    '/w/north/sources/b',
  )
  expect(within(southGroup).getByRole('link', { name: 'Source c' })).toHaveAttribute(
    'href',
    '/w/south/sources/c',
  )
})

it('leads from what waits to be sorted to the To sort view of each source it manages', async () => {
  mount(<SortNotice />, {
    admin: false,
    api: {
      '/me/inbox/routing/counts': counts([
        ['n', 'b', 3],
        ['s', 'c', 1],
      ]),
      '/workspaces/n/connections': [connection('b', 'shared')],
      // In South the person edits: the shared source there is not theirs to manage.
      '/workspaces/s/connections': [connection('c', 'shared', south)],
    },
  })
  const link = await screen.findByRole('link', { name: /Source b/ })
  expect(link).toHaveAttribute('href', '/w/north/sources/b?tab=unrouted')
  expect(link).toHaveTextContent('3 to sort')
  await waitFor(() => expect(screen.queryByRole('link', { name: /Source c/ })).toBeNull())
})

it('says nothing when nothing waits to be sorted', async () => {
  const fetch = mount(<SortNotice workspaceId="n" />, {
    api: { '/me/inbox/routing/counts': counts([]) },
  })
  await waitFor(() => expect(fetch).toHaveBeenCalled())
  expect(screen.queryByRole('heading', { name: 'Waiting to be sorted' })).toBeNull()
})

it('hides the instance sources still cached once the person is no longer an instance admin', async () => {
  const cached = (client: QueryClient) =>
    client.setQueryData(sourceKeys.instance, [connection('a', 'instance', south)])
  const fetch = mount(<SourcesPage />, {
    admin: false,
    all: true,
    seed: cached,
    api: {
      '/me/inbox/routing/counts': counts([['s', 'a', 2]]),
      '/workspaces/n/connections': [connection('b', 'shared')],
    },
  })
  expect(await screen.findByRole('link', { name: 'Source b' })).toBeVisible()
  await waitFor(() => expect(fetch).toHaveBeenCalled())
  expect(screen.queryByRole('heading', { name: 'Whole instance' })).toBeNull()
  expect(screen.queryByText('Source a')).toBeNull()
})

it('names no cached instance source in what waits to be sorted after a demotion', async () => {
  const fetch = mount(<SortNotice />, {
    admin: false,
    seed: (client) => {
      client.setQueryData(sourceKeys.instance, [connection('a', 'instance')])
      client.setQueryData(sourceKeys.list('n'), [connection('a', 'instance')])
    },
    api: {
      '/me/inbox/routing/counts': counts([['n', 'a', 2]]),
      '/workspaces/n/connections': [connection('a', 'instance')],
    },
  })
  await waitFor(() => expect(fetch).toHaveBeenCalled())
  await waitFor(() => expect(screen.queryByRole('link', { name: /Source a/ })).toBeNull())
  expect(screen.queryByRole('heading', { name: 'Waiting to be sorted' })).toBeNull()
})

it('links a source managed in one workspace whose items wait in another', async () => {
  mount(<SortNotice workspaceId="s" />, {
    admin: false,
    api: {
      // A North source the person administers routes its items to South.
      '/me/inbox/routing/counts': counts([['s', 'b', 5]]),
      '/workspaces/n/connections': [connection('b', 'shared')],
      '/workspaces/s/connections': [],
    },
  })
  const link = await screen.findByRole('link', { name: /Source b/ })
  expect(link).toHaveAttribute('href', '/w/north/sources/b?tab=unrouted')
  expect(link).toHaveTextContent('5 to sort')
})

it('opens an instance source in a workspace of the admin when they are not in its fallback', async () => {
  const east = { id: 'e', slug: 'east', name: 'East', kind: 'company', role: 'admin' } as Workspace
  mount(<InstanceSourcesPage />, {
    api: {
      '/instance/connections': [connection('a', 'instance', east)],
      '/me/inbox/routing/counts': counts([['e', 'a', 2]]),
    },
  })
  expect(await screen.findByRole('link', { name: 'Source a' })).toHaveAttribute(
    'href',
    '/w/north/sources/a',
  )
  expect(await screen.findByRole('link', { name: '2 to sort' })).toHaveAttribute(
    'href',
    '/w/north/sources/a?tab=unrouted',
  )
})
