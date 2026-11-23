import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'

type Component = typeof import('./PublicPage').PublicPage

let PublicPage: Component
let served: Record<string, unknown> = {}

beforeAll(async () => {
  // The public reader makes its own client when the module loads.
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () =>
        new Response(JSON.stringify(served), { headers: { 'content-type': 'application/json' } }),
    ),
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

async function open(data: Record<string, unknown>) {
  served = data
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/share/tok']}>
        <Routes>
          <Route path="/share/:token/:pageId?" element={<PublicPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await screen.findByRole('heading', { level: 1, name: 'Handbook' })
}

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
})
