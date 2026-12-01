import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { FactContradictions } from './FactContradictions'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function fact(id: string) {
  return {
    item: {
      id,
      project_id: 'project',
      kind: 'fact',
      title: null,
      created_at: '2026-11-20T10:00:00Z',
    },
    body: id,
    evidence: [],
  }
}

const pair = {
  id: 'pair',
  workspace_id: 'workspace',
  project_id: 'project',
  relation: 'contradict',
  status: 'open',
  facts: [fact('thirty'), fact('sixty')],
  resolution: null,
  winner_id: null,
  effective_on: null,
  first_context: null,
  second_context: null,
  current: true,
}

const requests: string[] = []

function show(open: unknown[], resolved: unknown[]) {
  requests.length = 0
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    expect(url.pathname).toBe('/api/v1/memory/contradictions')
    expect(url.searchParams.get('item_id')).toBe('thirty')
    const status = url.searchParams.get('status')!
    const currentOnly = url.searchParams.get('current_only') === 'true'
    const items = (status === 'open' ? open : resolved).filter(
      (pair) => !currentOnly || (pair as { current: boolean }).current,
    )
    requests.push(status)
    return Response.json({ items, next_cursor: null })
  })
  const workspace = { id: 'workspace', slug: 'acme', kind: 'company' } as Workspace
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
          <FactContradictions itemId="thirty" />
        </ShellPageContext.Provider>
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

it('says that another approved fact disagrees and links to the comparison', async () => {
  await i18n.changeLanguage('en')
  show([pair], [])
  expect(await screen.findByText(/Another approved fact says something different/)).toBeVisible()
  expect(screen.getByRole('link', { name: 'Compare the facts' })).toHaveAttribute(
    'href',
    '/w/acme/review/contradictions?case=pair',
  )
})

it('says what the last decision means for this fact', async () => {
  await i18n.changeLanguage('en')
  show(
    [],
    [
      {
        ...pair,
        status: 'resolved',
        resolution: 'supersede',
        winner_id: 'sixty',
        effective_on: '2026-12-01',
      },
    ],
  )
  expect(await screen.findByText(/Replaced from .* by a newer fact\./)).toBeVisible()
  expect(screen.getByRole('link', { name: 'See the decision' })).toHaveAttribute(
    'href',
    '/w/acme/review/contradictions?view=decisions&case=pair',
  )
})

it('says nothing of a decision taken on wording edited since', async () => {
  await i18n.changeLanguage('en')
  show(
    [],
    [{ ...pair, status: 'resolved', resolution: 'keep', winner_id: 'sixty', current: false }],
  )
  await waitFor(() => expect(requests.sort()).toEqual(['open', 'resolved']))
  await new Promise((resolve) => setTimeout(resolve))
  expect(screen.queryByRole('link')).not.toBeInTheDocument()
})
