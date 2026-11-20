import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'

const PAGE = {
  id: '00000000-0000-4000-8000-000000000001',
  title: 'Release checklist',
  kind: 'page',
  full_width: false,
  show_subpages: true,
  content: null,
  cover: null,
  workspace_name: null,
  appearance: { palette: 'plum', font_pair: 'inter' },
  pages: [
    {
      id: '00000000-0000-4000-8000-000000000001',
      parent_id: null,
      title: 'Release checklist',
      kind: 'page',
    },
  ],
}

const requests: string[] = []

// The public client takes the global fetch when the module loads: stub it first.
vi.stubGlobal(
  'fetch',
  vi.fn((request: Request) => {
    requests.push(new URL(request.url).pathname)
    return Promise.resolve(
      new Response(JSON.stringify(PAGE), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      }),
    )
  }),
)

const { PublicPage } = await import('./PublicPage')

beforeAll(async () => {
  await i18n.changeLanguage('en')
})

afterEach(() => {
  delete document.documentElement.dataset.palette
  delete document.documentElement.dataset.font
  localStorage.clear()
})

describe('PublicPage', () => {
  it('wears the palette and the font pair that come with the page, asking only public endpoints', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={['/share/tok']}>
          <Routes>
            <Route path="/share/:token" element={<PublicPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await screen.findByRole('heading', { level: 1, name: 'Release checklist' })
    expect(document.documentElement.dataset.palette).toBe('plum')
    expect(document.documentElement.dataset.font).toBe('inter')
    expect(requests).toEqual(['/api/v1/public/shares/tok'])
  })
})
