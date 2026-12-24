import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import i18n from '@/i18n'
import { ProjectBoards } from './ProjectBoards'

vi.mock('@/api/hooks', () => ({
  useLevels: () => ({ data: [{ rank: 10, name: 'Internal', color: '#2563eb' }] }),
}))
vi.mock('./useWhiteboardActions', () => ({
  useWhiteboardActions: () => ({ creating: false, createWhiteboard: vi.fn() }),
}))

function showBoards(hasPreview = false) {
  const flow = {
    id: 'flow',
    version: 1,
    has_preview: hasPreview,
    preview_pending: !hasPreview,
    title: 'Flow',
    icon: '🧭',
    level_rank: 10,
    updated_at: new Date(Date.now() - 3 * 86_400_000).toISOString(),
  }
  const empty = {
    ...flow,
    id: 'empty',
    version: 2,
    preview_pending: false,
    title: '',
    icon: null,
    updated_at: new Date().toISOString(),
  }
  const fetchBoards = vi.fn(async () => Response.json([flow, empty]))
  vi.stubGlobal('fetch', fetchBoards)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <ProjectBoards
          workspace={{ id: 'work', slug: 'work', kind: 'company' } as Workspace}
          project={{ id: 'project', slug: 'project', role: 'viewer' } as Project}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { flow, empty, fetchBoards }
}

afterEach(async () => {
  cleanup()
  vi.unstubAllGlobals()
  vi.useRealTimers()
  await i18n.changeLanguage('en')
})

it.each([
  ['en', 'Whiteboards', 'Outline of Flow', '3 days ago', 'Internal', 'Nothing drawn yet'],
  ['it', 'Lavagne', 'Schema di Flow', '3 giorni fa', 'Interno', 'Ancora niente di disegnato'],
])(
  'shows a localized board outline and blank card in %s',
  async (language, heading, outline, relativeTime, level, blank) => {
    await i18n.changeLanguage(language)
    showBoards()
    expect(screen.getByRole('heading', { name: heading })).toBeInTheDocument()
    const image = await screen.findByRole('img', { name: outline })
    expect(image).toHaveAttribute('src', '/api/v1/whiteboards/flow/preview?v=1&outline=true')
    fireEvent.load(image)
    expect(image).toHaveClass('opacity-40')
    expect(screen.getByText(relativeTime)).toBeInTheDocument()
    expect(screen.getAllByText(level)).toHaveLength(2)
    expect(screen.getByText(blank)).toBeInTheDocument()
  },
)

it('polls for an old pending board and stops when only an empty board lacks a preview', async () => {
  vi.useFakeTimers()
  const { flow, empty, fetchBoards } = showBoards()
  await act(async () => vi.advanceTimersByTimeAsync(20))
  expect(screen.getByRole('img', { name: 'Outline of Flow' })).toBeInTheDocument()

  fetchBoards.mockImplementation(async () =>
    Response.json([{ ...flow, has_preview: true, preview_pending: false }, empty]),
  )
  await act(async () => vi.advanceTimersByTimeAsync(3100))

  const preview = screen.getByRole('img', { name: 'Preview of Flow' })
  expect(preview).toHaveAttribute('src', '/api/v1/whiteboards/flow/preview?v=1')
  expect(fetchBoards).toHaveBeenCalledTimes(2)
  await act(async () => vi.advanceTimersByTimeAsync(3100))
  expect(fetchBoards).toHaveBeenCalledTimes(2)
})

it('shows the board emoji on its card even when it has a preview', async () => {
  showBoards(true)
  const card = await screen.findByRole('link', { name: /Flow/ })
  expect(card).toHaveTextContent('🧭')
  expect(screen.getByText('🧭')).toHaveAttribute('aria-hidden', 'true')
  expect(screen.getByRole('img', { name: 'Preview of Flow' })).toBeInTheDocument()
})
