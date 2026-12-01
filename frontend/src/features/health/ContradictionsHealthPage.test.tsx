import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { ContradictionsHealthPage } from './ContradictionsHealthPage'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('shows the decisions on facts that disagreed under knowledge health', async () => {
  await i18n.changeLanguage('en')
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname === '/api/v1/workspaces/workspace/projects') {
      return Response.json([{ id: 'project', name: 'Sales', role: 'editor' }])
    }
    if (url.pathname === '/api/v1/workspaces/workspace/members') return Response.json([])
    if (url.pathname === '/api/v1/memory/contradictions') {
      expect(url.searchParams.get('status')).toBe('resolved')
      return Response.json({ items: [], next_cursor: null })
    }
    throw new Error(`Unexpected request: ${url.pathname}`)
  })
  const workspace = { id: 'workspace', slug: 'acme', kind: 'company' } as Workspace
  render(
    <MemoryRouter initialEntries={['/w/acme/health/contradictions?view=decisions']}>
      <QueryClientProvider client={new QueryClient()}>
        <ShellPageContext.Provider
          value={{
            workspace,
            setTitle: () => {},
            topBarSlots: { level: null, presence: null, actions: null },
          }}
        >
          <TooltipProvider>
            <ContradictionsHealthPage />
          </TooltipProvider>
        </ShellPageContext.Provider>
      </QueryClientProvider>
    </MemoryRouter>,
  )

  const nav = screen.getByRole('navigation', { name: 'Knowledge health' })
  expect(nav).toHaveTextContent('Pages to review')
  expect(screen.getByRole('link', { name: 'Contradictions' })).toHaveAttribute(
    'href',
    '/w/acme/health/contradictions',
  )
  expect(await screen.findByRole('heading', { name: 'No decisions yet' })).toBeVisible()
})
