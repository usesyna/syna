import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import i18n from '@/i18n'
import { ProjectContents } from './ProjectContents'

vi.mock('@/api/hooks', () => ({
  useLevels: () => ({ data: [{ rank: 10, name: 'Internal', color: '#2563eb' }] }),
}))

function showBoards({ hasPreview = false, boards = true, role = 'viewer' } = {}) {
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
    level_rank: 0,
    title: '',
    icon: null,
    updated_at: new Date().toISOString(),
  }
  const fetchBoards = vi.fn(async () => Response.json(boards ? [flow, empty] : []))
  vi.stubGlobal('fetch', (request: Request) =>
    new URL(request.url).pathname.endsWith('/whiteboards')
      ? fetchBoards()
      : Promise.resolve(Response.json([])),
  )
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <ProjectContents
          workspace={{ id: 'work', slug: 'work', kind: 'company' } as Workspace}
          project={{ id: 'project', slug: 'project', role, default_level_rank: 0 } as Project}
          before={<p>Latest changes</p>}
          empty={<p>How do you want to start?</p>}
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

it('lists the whiteboards with what they look like, and only the name of an empty one', async () => {
  showBoards()
  const image = await screen.findByRole('img', { name: 'Outline of Flow' })
  expect(image).toHaveAttribute('src', '/api/v1/whiteboards/flow/preview?v=1&outline=true')
  fireEvent.load(image)
  expect(image).toHaveClass('opacity-40')
  expect(screen.getByRole('link', { name: /Flow.*3 days ago/ })).toHaveTextContent('🧭')
  expect(screen.getByText('Latest changes')).toBeInTheDocument()
  expect(screen.getAllByRole('img')).toHaveLength(1)
  // Only the row whose level is not the project's.
  expect(screen.getAllByText('Internal')).toHaveLength(1)
})

it('keeps the way to the trash once a project has nothing left', async () => {
  showBoards({ boards: false, role: 'editor' })
  expect(await screen.findByText('How do you want to start?')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Trash' })).toHaveAttribute(
    'href',
    '/w/work/p/project/trash',
  )
  cleanup()
  showBoards({ boards: false })
  expect(await screen.findByText('How do you want to start?')).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: 'Trash' })).not.toBeInTheDocument()
})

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
