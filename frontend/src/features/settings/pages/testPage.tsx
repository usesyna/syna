import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import type { ComponentType } from 'react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { vi } from 'vitest'
import type { Me, Workspace } from '@/api/hooks'
import { queryKeys } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import { Toaster } from '@/lib/toast'

export const workspace = {
  id: 'w1',
  slug: 'acme',
  name: 'Acme',
  kind: 'company',
  role: 'owner',
  clearance_rank: 30,
  page_display: { full_width: true, show_subpages: true, show_backlinks: true, page_layout: null },
  duties: [],
  role_needed: {
    create_projects: 'admin',
    public_links: 'editor',
    export: 'guest',
    guests: 'admin',
    personal_sources: 'editor',
    connect_apps: 'guest',
    create_agents: 'admin',
  },
} as Partial<Workspace> as Workspace

export interface Sent {
  method: string
  path: string
  search: string
  body: unknown
}

type Answer = unknown | ((body: unknown) => unknown)

/** For tests: draws a page of Settings for the person who runs the server, with canned answers. */
export function showPage(Page: ComponentType, answers: Record<string, Answer>, path = '/') {
  const sent: Sent[] = []
  const known: Record<string, Answer> = { 'GET instance': { capabilities: [] }, ...answers }
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const request = input as Request
      const { pathname, search } = new URL(request.url)
      const text = await request.text()
      const body: unknown = text ? JSON.parse(text) : undefined
      const { method } = request
      const name = pathname.replace('/api/v1/', '')
      if (method !== 'GET') sent.push({ method, path: name, search, body })
      const answer = known[`${method} ${name}`]
      const value: unknown =
        typeof answer === 'function' ? (answer as (body: unknown) => unknown)(body) : answer
      if (value instanceof Response) return value
      return new Response(JSON.stringify(value ?? []), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, {
    user: { id: 'u1', name: 'Maya', email: 'maya@acme.com', is_instance_admin: true },
    workspaces: [workspace],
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
