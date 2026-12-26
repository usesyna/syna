import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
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

function LocationProbe() {
  const { pathname, search } = useLocation()
  return <output data-testid="location">{pathname + search}</output>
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
          <LocationProbe />
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  await screen.findByRole('heading', {
    hidden: true,
    level: 1,
    name: (data.title as string) ?? 'Handbook',
  })
}

function cell(text: string | null, over: Record<string, unknown> = {}) {
  return { text, target: null, placeholder: false, color: null, status_group: null, ...over }
}

const columns = [
  { id: 'title', name: 'Name', type: 'title' },
  { id: 'stage', name: 'Stage', type: 'select' },
  { id: 'owner', name: 'Owner', type: 'person' },
]

function definition(name: string, rowOpen = 'center') {
  return { id: name, name, layout: 'table', group_by: null, columns, row_open: rowOpen }
}

function view(
  name: string,
  rows: { id: string; cells: Record<string, unknown[]> }[],
  rowOpen = 'center',
) {
  return { ...definition(name, rowOpen), card_size: 'medium', groups: [{ name: null, rows }] }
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
  it('says the page may be outdated, without saying who asked or why', async () => {
    await open(shared({ needs_redo: true, possibly_stale: true }))
    expect(
      screen.getByText('This page may be outdated.').closest('[role="status"]'),
    ).toHaveTextContent(
      'This page may be outdated. Someone asked for it to be redone. Something it was written from changed after it was written.',
    )
  })

  it('says nothing of a page that holds', async () => {
    await open(shared({ needs_redo: false, possibly_stale: false }))
    expect(screen.queryByText('This page may be outdated.')).toBeNull()
  })

  it('lists only the sub-pages the link serves, under the text', async () => {
    await open(shared({ full_width: undefined, show_subpages: undefined }))
    expect(screen.getByRole('main')).toHaveClass('max-w-full')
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
    await act(() => client.refetchQueries({ queryKey: ['public-share', 'tok', 'view'] }))
    expect(await screen.findByText(/This view could not be loaded/)).toBeInTheDocument()
    expect(screen.queryByText('My bug')).toBeNull()
    refused.delete(path)
  })

  describe('opening a row over its table', () => {
    const rowPath = '/api/v1/public/shares/tok/pages/bug'
    const bugPage = {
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
    }

    afterEach(() => {
      servedViews.delete(rowPath)
      refused.delete(rowPath)
    })

    it('opens the row in a dialog, keeps it in the address and closes it with Escape', async () => {
      servedViews.set(rowPath, bugPage)
      await open(tickets)
      const user = userEvent.setup()
      await user.click(screen.getByRole('link', { name: 'Login bug' }))
      const dialog = await screen.findByRole('dialog', { name: 'Login bug' })
      expect(await within(dialog).findByText('Steps to reproduce')).toBeInTheDocument()
      expect(within(dialog).getByText('Stage')).toBeInTheDocument()
      expect(within(dialog).getByText('Open')).toBeInTheDocument()
      expect(screen.getByTestId('location')).toHaveTextContent('/share/tok?row=bug')
      await user.keyboard('{Escape}')
      expect(screen.queryByRole('dialog')).toBeNull()
      expect(screen.getByTestId('location')).toHaveTextContent(/^\/share\/tok$/)
    })

    it('says in the dialog that a row may be outdated', async () => {
      servedViews.set(rowPath, { ...bugPage, needs_redo: true })
      await open(tickets)
      const user = userEvent.setup()
      await user.click(screen.getByRole('link', { name: 'Login bug' }))
      const dialog = await screen.findByRole('dialog', { name: 'Login bug' })
      expect(await within(dialog).findByText('This page may be outdated.')).toBeVisible()
    })

    it('opens the row of the address when the table is opened', async () => {
      servedViews.set(rowPath, bugPage)
      await open(tickets, '/share/tok?row=bug')
      const dialog = await screen.findByRole('dialog', { name: 'Login bug' })
      expect(await within(dialog).findByText('Steps to reproduce')).toBeInTheDocument()
    })

    it.each(['kid', 'missing'])(
      'shows nothing for %s, which is no row of the database',
      async (id) => {
        await open(tickets, `/share/tok?row=${id}`)
        expect(screen.queryByRole('dialog')).toBeNull()
      },
    )

    it('leaves a plain click to the browser for a modified click', async () => {
      servedViews.set(rowPath, bugPage)
      await open(tickets)
      const user = userEvent.setup()
      await user.keyboard('{Control>}')
      await user.click(screen.getByRole('link', { name: 'Login bug' }))
      expect(screen.queryByRole('dialog')).toBeNull()
    })

    it('goes to the page of the row when the view opens rows as pages', async () => {
      servedViews.set(rowPath, bugPage)
      await open({
        ...tickets,
        views: [definition('All tickets', 'full')],
        view: view('All tickets', [loginBug], 'full'),
      })
      await userEvent.click(screen.getByRole('link', { name: 'Login bug' }))
      expect(await screen.findByText('Steps to reproduce')).toBeInTheDocument()
      expect(screen.queryByRole('dialog')).toBeNull()
      expect(screen.getByTestId('location')).toHaveTextContent('/share/tok/bug')
    })

    it('says a row is not available when the link no longer serves it', async () => {
      refused.add(rowPath)
      await open(tickets, '/share/tok?row=bug')
      const dialog = await screen.findByRole('dialog', { name: 'This row is not available.' })
      expect(within(dialog).queryByText('Login bug')).toBeNull()
      expect(within(dialog).queryByText('Steps to reproduce')).toBeNull()
    })

    it('returns focus to the link of the row after Escape', async () => {
      servedViews.set(rowPath, bugPage)
      await open(tickets)
      const user = userEvent.setup()
      const link = screen.getByRole('link', { name: 'Login bug' })
      await user.click(link)
      await screen.findByRole('dialog', { name: 'Login bug' })
      await user.keyboard('{Escape}')
      await waitFor(() => expect(link).toHaveFocus())
    })

    it('lists the pages inside a row in its dialog, as its page does', async () => {
      servedViews.set(rowPath, {
        ...bugPage,
        pages: [
          ...bugPage.pages,
          { id: 'steps', parent_id: 'bug', title: 'Reproduction', kind: 'doc' },
        ],
      })
      await open(tickets, '/share/tok?row=bug')
      const dialog = await screen.findByRole('dialog', { name: 'Login bug' })
      expect(await within(dialog).findByRole('link', { name: 'Reproduction' })).toHaveAttribute(
        'href',
        '/share/tok/steps',
      )
    })
  })
})
