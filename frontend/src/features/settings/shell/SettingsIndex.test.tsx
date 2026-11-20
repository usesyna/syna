import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider, useLocation } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Me, Project, Workspace } from '@/api/hooks'
import { queryKeys } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { SettingsSidebar } from './SettingsIndex'

function workspace(
  slug: string,
  name: string,
  role: Workspace['role'],
  kind: Workspace['kind'] = 'company',
) {
  return { id: `id-${slug}`, slug, name, role, kind, icon: null } as Workspace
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

function renderIndex(path: string, instanceAdmin = false) {
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>().mockImplementation((input) => {
      const url = new URL((input as Request).url)
      const body = url.pathname.endsWith('/projects') ? projects : []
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
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('groups the settings by who they apply to, the server only for its admins', () => {
    const index = renderIndex('/settings/you/profile')
    expect(within(index).getByRole('heading', { name: 'You' })).toBeInTheDocument()
    expect(within(index).getByRole('heading', { name: 'Workspaces' })).toBeInTheDocument()
    expect(within(index).queryByRole('heading', { name: 'Server' })).not.toBeInTheDocument()
    expect(within(index).getByRole('link', { name: 'Profile' })).toHaveAttribute(
      'aria-current',
      'page',
    )
  })

  it('shows the server to an instance admin', () => {
    const index = renderIndex('/settings/server/ask', true)
    expect(within(index).getByRole('heading', { name: 'Server' })).toBeInTheDocument()
    expect(within(index).getByRole('link', { name: 'Ask Syna' })).toHaveAttribute(
      'aria-current',
      'page',
    )
  })

  it('opens one workspace at a time, like an accordion, with its pages under its row', async () => {
    const user = userEvent.setup()
    const index = renderIndex('/settings/w/acme/levels')
    const acmeRow = within(index).getByRole('link', { name: /^Acme/ })
    const northRow = within(index).getByRole('link', { name: /^North/ })
    expect(acmeRow).toHaveAttribute('aria-expanded', 'true')
    expect(northRow).toHaveAttribute('aria-expanded', 'false')
    expect(within(index).getByRole('link', { name: /Confidentiality levels/ })).toHaveAttribute(
      'aria-current',
      'page',
    )

    await user.click(northRow)
    expect(screen.getByTestId('where')).toHaveTextContent('/settings/w/north/general')
    expect(within(index).getByRole('link', { name: /^North/ })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
    expect(within(index).getByRole('link', { name: /^Acme/ })).toHaveAttribute(
      'aria-expanded',
      'false',
    )

    // On its own pages, the open workspace folds and unfolds in place.
    await user.click(within(index).getByRole('link', { name: /^North/ }))
    expect(within(index).getByRole('link', { name: /^North/ })).toHaveAttribute(
      'aria-expanded',
      'false',
    )
    expect(screen.getByTestId('where')).toHaveTextContent('/settings/w/north/general')
  })

  it('marks what the person may only read', () => {
    const index = renderIndex('/settings/w/acme/general')
    const locked = (name: RegExp) =>
      within(within(index).getByRole('link', { name })).queryByRole('img', { name: 'Read only' })
    expect(locked(/^Who sees what/)).toBeInTheDocument()
    expect(locked(/^General/)).toBeInTheDocument()
    expect(locked(/^People/)).not.toBeInTheDocument()
  })

  it('filters the projects, the ones the person changes first, the others on demand', async () => {
    const user = userEvent.setup()
    const index = renderIndex('/settings/w/acme/general')
    await user.click(await within(index).findByRole('button', { name: /^All projects/ }))
    await user.type(
      within(index).getByRole('searchbox', { name: /Filter the 3 projects/ }),
      'launch',
    )
    const panel = within(index).getByRole('button', { name: /^All projects/ })
      .nextElementSibling as HTMLElement
    expect(within(panel).getByRole('link', { name: 'Launch plan' })).toBeInTheDocument()
    expect(within(panel).queryByRole('link', { name: /Launch lab/ })).not.toBeInTheDocument()
    await user.click(
      within(panel).getByRole('switch', { name: /Also show the read-only ones \(2\)/ }),
    )
    expect(within(panel).getByRole('link', { name: /Launch lab/ })).toBeInTheDocument()
    expect(within(panel).queryByRole('link', { name: /Atlas/ })).not.toBeInTheDocument()
  })
})
