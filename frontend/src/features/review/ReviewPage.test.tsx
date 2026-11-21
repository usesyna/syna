import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { ReviewPage } from './ReviewPage'

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('restores the draft beside the refreshed fact after a revision conflict', async () => {
  await i18n.changeLanguage('en')
  const submissions: unknown[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    const { pathname } = new URL(request.url)
    if (pathname === '/api/v1/workspaces/workspace/projects') {
      return Response.json([{ id: 'project', name: 'General', role: 'editor' }])
    }
    if (pathname === '/api/v1/memory/review') {
      const refreshed = submissions.length > 0
      return Response.json({
        items: [
          {
            item: {
              id: 'fact',
              project_id: 'project',
              kind: 'fact',
              source_type: 'manual',
              title: refreshed ? 'Current title' : 'Original title',
              review_status: 'pending',
              review_revision: refreshed ? 'current' : 'original',
            },
            body: refreshed ? 'Text from the other editor' : 'Original text',
            evidence: [],
            reports: [],
          },
        ],
      })
    }
    if (pathname === '/api/v1/memory/items/fact/review') {
      submissions.push(await request.json())
      return submissions.length === 1
        ? Response.json({ code: 'fact.revision_conflict' }, { status: 409 })
        : Response.json({})
    }
    throw new Error(`Unexpected request: ${pathname}`)
  })
  const workspace = { id: 'workspace', slug: 'workspace', kind: 'personal' } as Workspace
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient()}>
        <ShellPageContext.Provider
          value={{
            workspace,
            setTitle: () => {},
            topBarSlots: { level: null, presence: null, actions: null },
          }}
        >
          <TooltipProvider>
            <ReviewPage />
          </TooltipProvider>
        </ShellPageContext.Provider>
      </QueryClientProvider>
    </MemoryRouter>,
  )

  fireEvent.click(await screen.findByRole('button', { name: /edit and approve/i }))
  fireEvent.change(screen.getByRole('textbox', { name: 'Title of the fact' }), {
    target: { value: 'My title' },
  })
  fireEvent.change(screen.getByRole('textbox', { name: 'Text of the fact' }), {
    target: { value: 'My correction' },
  })
  vi.useFakeTimers()
  fireEvent.click(screen.getByRole('button', { name: /save and approve/i }))
  await act(async () => vi.advanceTimersByTimeAsync(6100))
  vi.useRealTimers()

  expect(await screen.findByRole('heading', { name: 'Current title' })).toBeVisible()
  expect(screen.getByText('Text from the other editor')).toBeVisible()
  expect(screen.getByText('Your draft')).toBeVisible()
  expect(screen.getByRole('textbox', { name: 'Title of the fact' })).toHaveValue('My title')
  expect(screen.getByRole('textbox', { name: 'Text of the fact' })).toHaveValue('My correction')
  expect(submissions).toEqual([
    { decision: 'approve', title: 'My title', body: 'My correction', review_revision: 'original' },
  ])

  vi.useFakeTimers()
  fireEvent.click(screen.getByRole('button', { name: /save and approve/i }))
  await act(async () => vi.advanceTimersByTimeAsync(6100))
  expect(submissions[1]).toEqual({
    decision: 'approve',
    title: 'My title',
    body: 'My correction',
    review_revision: 'current',
  })
})
