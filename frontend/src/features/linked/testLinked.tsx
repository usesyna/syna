import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { vi } from 'vitest'
import type { InstanceInfo } from '@/api/hooks'
import { queryKeys } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { Toaster } from '@/lib/toast'
import type { LinkedServer } from './api'
import { LinkedDatabase } from './LinkedDatabase'
import { LinkedLayout } from './LinkedLayout'
import { LinkedPage } from './LinkedPage'
import { LinkedSearch } from './LinkedSearch'

export const server = {
  id: 's1',
  origin: 'https://syna.example.org',
  host: 'syna.example.org',
  name: 'Community',
  icon: null,
  account_name: 'Maya',
  account_email: 'maya@example.org',
  read_only: false,
  state: 'linked',
  abilities: ['browse', 'pages', 'databases', 'edit_rows', 'search', 'notifications'],
  linked_at: '2026-12-01T10:00:00Z',
} as LinkedServer

type Answer = (url: URL, body: unknown) => unknown

/** What this server answers when the other one, or itself, refuses. */
export const refusal = (status: number, code: string) =>
  Response.json({ code, detail: '', params: {} }, { status })

/** For tests: the area of a linked server, with canned answers of this server by path. */
export function showLinked(path: string, answers: Record<string, unknown>) {
  const asked: { method: string; path: string; query: URLSearchParams; body: unknown }[] = []
  const known: Record<string, unknown> = {
    'GET linked-servers': [server],
    'GET linked-servers/s1/notifications/count': { total: 0 },
    'GET linked-servers/s1/workspaces': [],
    ...answers,
  }
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    const name = `${request.method} ${url.pathname.replace('/api/v1/', '')}`
    const text = await request.text()
    const body: unknown = text ? JSON.parse(text) : undefined
    asked.push({ method: request.method, path: name.split(' ')[1]!, query: url.searchParams, body })
    const answer = known[name]
    const value: unknown =
      typeof answer === 'function' ? await (answer as Answer)(url, body) : answer
    return value instanceof Response ? value : Response.json(value ?? {})
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.instance, {
    capabilities: ['linked_servers'],
  } as unknown as InstanceInfo)
  const router = createMemoryRouter(
    [
      {
        path: '/servers/:serverId',
        element: <LinkedLayout />,
        children: [
          { path: 'pages/:pageId', element: <LinkedPage /> },
          { path: 'databases/:databaseId', element: <LinkedDatabase /> },
          { path: 'search', element: <LinkedSearch /> },
        ],
      },
      { path: '*', element: null },
    ],
    { initialEntries: [`/servers/s1/${path}`] },
  )
  const view = render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <Toaster>
          <RouterProvider router={router} />
        </Toaster>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return { asked, client, router, answers: known, ...view }
}
