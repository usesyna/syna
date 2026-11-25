import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'

type Component = typeof import('./PublicPage').PublicPage

let PublicPage: Component
let served: Record<string, unknown> = {}
// Other views of a database, by the address that reads them.
const servedViews = new Map<string, Record<string, unknown>>()
const requested: string[] = []
// Addresses that answer as a link that no longer serves them.
const refused = new Set<string>()
let client: QueryClient

beforeAll(async () => {
  // The public reader makes its own client when the module loads.
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request | string) => {
      const url = new URL(typeof input === 'string' ? input : input.url, 'http://localhost')
      requested.push(url.pathname)
      const gone = refused.has(url.pathname)
      const body = gone
        ? { detail: 'Gone', code: 'public_link.not_found', params: {} }
        : (servedViews.get(url.pathname) ?? served)
      return new Response(JSON.stringify(body), {
        status: gone ? 404 : 200,
        headers: { 'content-type': 'application/json' },
      })
    }),
  )
  PublicPage = (await import('./PublicPage')).PublicPage
  await i18n.changeLanguage('en')
})

afterAll(() => {
  vi.unstubAllGlobals()
})

function shared(over: Record<string, unknown> = {}) {
  return {
    id: 'root',
    title: 'Handbook',
    kind: 'doc',
    full_width: false,
    show_subpages: true,
    content: null,
    cover: null,
    workspace_name: 'Acme',
    appearance: { palette: 'pine', font_pair: 'syna' },
    pages: [
      { id: 'root', parent_id: null, title: 'Handbook', kind: 'doc' },
      { id: 'kid', parent_id: 'root', title: 'Onboarding', kind: 'doc' },
    ],
    ...over,
  }
}

async function open(data: Record<string, unknown>, path = '/share/tok') {
  served = data
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/share/:token/:pageId?" element={<PublicPage />} />
          </Routes>
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  await screen.findByRole('heading', { level: 1, name: (data.title as string) ?? 'Handbook' })
}

function cell(text: string | null, over: Record<string, unknown> = {}) {
  return { text, target: null, placeholder: false, color: null, status_group: null, ...over }
}

const columns = [
  { id: 'title', name: 'Name', type: 'title' },
  { id: 'stage', name: 'Stage', type: 'select' },
  { id: 'owner', name: 'Owner', type: 'person' },
]

function definition(name: string) {
  return { id: name, name, layout: 'table', group_by: null, columns }
}

function view(name: string, rows: { id: string; cells: Record<string, unknown[]> }[]) {
  return { ...definition(name), card_size: 'medium', groups: [{ name: null, rows }] }
}

const loginBug = {
  id: 'bug',
  cells: {
    title: [cell('Login bug', { target: 'bug' })],
    stage: [cell('Open', { color: 'green' })],
    owner: [cell(null, { placeholder: true })],
  },
}

const tickets = shared({
  id: 'root',
  title: 'Tickets',
  kind: 'database',
  description: 'Ideas we may ship',
  views: [definition('All tickets'), definition('Mine')],
  view: view('All tickets', [loginBug]),
  pages: [
    { id: 'root', parent_id: null, title: 'Tickets', kind: 'database' },
    { id: 'bug', parent_id: 'root', title: 'Login bug', kind: 'row' },
  ],
})

describe('the public page', () => {
  it('lists only the sub-pages the link serves, under the text', async () => {
    await open(shared({ full_width: undefined, show_subpages: undefined }))
    expect(screen.getByRole('main').parentElement).toHaveClass('max-w-full')
    const section = screen.getByRole('region', { name: 'Pages inside' })
    expect(section).toHaveTextContent('Onboarding')
    expect(section).not.toHaveTextContent('Handbook')
  })

  it('leaves the list out when its editors turned it off, or when nothing is served', async () => {
    await open(shared({ show_subpages: false }))
    expect(screen.queryByRole('region', { name: 'Pages inside' })).toBeNull()
  })

  it('has no list when the link serves no sub-page, and never one of linked pages', async () => {
    await open(shared({ pages: [{ id: 'root', parent_id: null, title: 'Handbook', kind: 'doc' }] }))
    expect(screen.queryByRole('region', { name: 'Pages inside' })).toBeNull()
    expect(screen.queryByText('Linked from')).toBeNull()
  })

  it('shows a database as a table of the rows it serves, with its description', async () => {
    await open(tickets)
    expect(screen.getByText('Ideas we may ship')).toBeInTheDocument()
    const table = screen.getByRole('table', { name: 'All tickets' })
    expect(within(table).getByRole('link', { name: 'Login bug' })).toHaveAttribute(
      'href',
      '/share/tok/bug',
    )
    expect(within(table).getByText('Open')).toBeInTheDocument()
    expect(within(table).getByText('Private content')).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Database views' })).toHaveTextContent('Mine')
    expect(requested.some((path) => path.includes('/views/'))).toBe(false)
    // The rows are in the table: no list of sub-pages repeats them.
    expect(screen.queryByRole('region', { name: 'Pages inside' })).toBeNull()
  })

  it('shows the properties of a row above its text', async () => {
    await open(
      {
        ...tickets,
        id: 'bug',
        title: 'Login bug',
        kind: 'row',
        description: null,
        views: null,
        view: null,
        content: {
          type: 'doc',
          content: [
            {
              type: 'blockGroup',
              content: [
                {
                  type: 'blockContainer',
                  content: [
                    { type: 'paragraph', content: [{ type: 'text', text: 'Steps to reproduce' }] },
                  ],
                },
              ],
            },
          ],
        },
        row: { columns: columns.slice(1), cells: loginBug.cells },
      },
      '/share/tok/bug',
    )
    const properties = screen.getByText('Stage').closest('dl')!
    expect(within(properties).getByText('Owner')).toBeInTheDocument()
    expect(within(properties).getByText('Open')).toBeInTheDocument()
    expect(within(properties).getByText('Private content')).toBeInTheDocument()
    const text = screen.getByText('Steps to reproduce')
    expect(properties.compareDocumentPosition(text) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('reads another view of a database when it is chosen', async () => {
    const mine = { ...loginBug, id: 'mine', cells: { ...loginBug.cells, title: [cell('My bug')] } }
    servedViews.set('/api/v1/public/shares/tok/pages/root/views/Mine', view('Mine', [mine]))
    await open(tickets)
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Database views' }), 'Mine')
    const table = await screen.findByRole('table', { name: 'Mine' })
    expect(within(table).getByText('My bug')).toBeInTheDocument()
    expect(requested).toContain('/api/v1/public/shares/tok/pages/root/views/Mine')
  })

  it('drops the rows of a view once the link refuses to serve it', async () => {
    const path = '/api/v1/public/shares/tok/pages/root/views/Mine'
    const mine = { ...loginBug, id: 'mine', cells: { ...loginBug.cells, title: [cell('My bug')] } }
    servedViews.set(path, view('Mine', [mine]))
    await open(tickets)
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Database views' }), 'Mine')
    expect(await screen.findByText('My bug')).toBeInTheDocument()
    refused.add(path)
    await act(() => client.refetchQueries({ queryKey: ['public-share-view'] }))
    expect(await screen.findByText(/This view could not be loaded/)).toBeInTheDocument()
    expect(screen.queryByText('My bug')).toBeNull()
    refused.delete(path)
  })
})
