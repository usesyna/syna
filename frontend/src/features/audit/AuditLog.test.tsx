import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import i18n from '@/i18n'
import { AuditLog } from './AuditLog'
import type { AuditScope } from './AuditLog'
import type { AuditEvent } from './describe'

function write(id: string, tool: string, type = 'page'): AuditEvent {
  return {
    id,
    action: 'mcp.write',
    actor: { user_id: 'ada', name: 'Ada', email: null, token_id: 'one', token_name: null },
    occurred_at: '2026-11-17T10:00:00Z',
    outcome: 'success',
    workspace_id: null,
    target_type: type,
    target_id: id,
    metadata: { client_name: 'Import agent', tool },
    ip: null,
  }
}

afterEach(() => vi.unstubAllGlobals())

it.each<AuditScope>([{ kind: 'workspace', workspaceId: 'w1' }, { kind: 'instance' }])(
  'discloses each write in API order in the $kind log and respects the cursor',
  async (scope) => {
    await i18n.changeLanguage('en')
    const cursors: (string | null)[] = []
    vi.stubGlobal('fetch', async (request: Request) => {
      const cursor = new URL(request.url).searchParams.get('cursor')
      cursors.push(cursor)
      return Response.json(
        cursor
          ? {
              items: [write('older', 'update_page')],
              next_cursor: null,
            }
          : {
              items: [
                write('first', 'create_page'),
                write('second', 'update_page'),
                {
                  ...write('manual', ''),
                  action: 'auth.sign_out',
                  actor: {
                    user_id: 'ada',
                    name: 'Ada',
                    email: null,
                    token_id: null,
                    token_name: null,
                  },
                },
                write('third', 'create_page'),
                write('fourth', 'update_database', 'database'),
              ],
              next_cursor: 'older-events',
            },
      )
    })
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: Infinity } },
    })
    client.setQueryData(queryKeys.me, { user: { name: 'Ada' }, workspaces: [] })
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <AuditLog
            scope={scope}
            actions={[]}
            people={[]}
            context={{ levelName: String, projectName: () => undefined }}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const pages = await screen.findByRole('button', { name: 'Import agent updated 2 pages' })
    expect(pages).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText(/Created a page/)).toBeNull()
    expect(screen.getByText('signed out')).toHaveTextContent('Ada signed out')
    expect(screen.getByRole('button', { name: 'Import agent made 2 changes' })).toBeVisible()
    fireEvent.click(pages)
    expect(pages).toHaveAttribute('aria-expanded', 'true')
    const rows = within(pages.closest('li')!).getAllByRole('listitem')
    expect(rows).toHaveLength(2)
    expect(rows[0]).toHaveTextContent('Created a page')
    expect(rows[1]).toHaveTextContent('Updated a page')
    fireEvent.click(pages)
    expect(screen.queryByText(/Updated a page/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Show more' }))
    // The writes go on under the same day: the older one joins the last burst.
    expect(await screen.findByRole('button', { name: 'Import agent made 3 changes' })).toBeVisible()
    expect(pages).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull()
    expect(cursors).toEqual([null, 'older-events'])
  },
)

it('keeps what the writes did along the way inside their burst, named after the token', async () => {
  await i18n.changeLanguage('it')
  const named = (event: AuditEvent): AuditEvent => ({
    ...event,
    actor: { ...event.actor!, token_name: 'Importatore' },
  })
  vi.stubGlobal('fetch', async () =>
    Response.json({
      items: [
        named(write('first', 'update_page')),
        {
          ...named(write('version', '')),
          action: 'page_revision.create',
          target_type: 'page_revision',
          metadata: { kind: 'manual' },
        },
        {
          ...write('mirror', ''),
          action: 'memory_item.update',
          actor: null,
          target_type: 'memory_item',
          metadata: { kind: 'page', source_type: 'page' },
        },
        named(write('second', 'update_page')),
      ],
      next_cursor: null,
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, { user: { name: 'Ada' }, workspaces: [] })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <AuditLog
          scope={{ kind: 'workspace', workspaceId: 'w1' }}
          actions={[]}
          people={[]}
          context={{ levelName: String, projectName: () => undefined }}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const burst = await screen.findByRole('button', { name: /^Importatore .* 2 pagine$/ })
  fireEvent.click(burst)
  expect(within(burst.closest('li')!).getAllByRole('listitem')).toHaveLength(4)
  await i18n.changeLanguage('en')
})

it('starts again from the first page when the server no longer reads the cursor', async () => {
  await i18n.changeLanguage('en')
  let stale = false
  vi.stubGlobal('fetch', async (request: Request) => {
    if (!new URL(request.url).searchParams.get('cursor'))
      return Response.json({
        items: [write(stale ? 'fresh' : 'first', 'create_page')],
        next_cursor: stale ? null : 'old',
      })
    stale = true
    return Response.json({ detail: 'No', code: 'audit.invalid_cursor' }, { status: 422 })
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, { user: { name: 'Ada' }, workspaces: [] })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <AuditLog
          scope={{ kind: 'instance' }}
          actions={[]}
          people={[]}
          context={{ levelName: String, projectName: () => undefined }}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  fireEvent.click(await screen.findByRole('button', { name: 'Show more' }))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull())
  expect(screen.getByText(/Created a page/)).toBeVisible()
  expect(screen.queryByRole('alert')).toBeNull()
})
