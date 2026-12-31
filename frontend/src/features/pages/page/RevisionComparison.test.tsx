import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { useRevisions } from '../api'
import type { PageRevision, PageRevisionComparison } from '../api'
import { RevisionComparison } from './RevisionComparison'

const source: PageRevision = {
  id: 'older',
  kind: 'manual',
  label: 'Before launch',
  agent: null,
  agent_token_id: null,
  agent_client: null,
  title: 'Launch plan',
  created_at: '2026-11-16T10:00:00Z',
  created_by_id: 'editor',
  created_by_name: 'Giulia',
  restored_from_id: null,
  origin: null,
}

const comparison: PageRevisionComparison = {
  title: 'Launch plan',
  current_version: 3,
  rows: [
    {
      id: 'first',
      kind: 'changed',
      before: { type: 'paragraph', text: 'Launch in April', checked: null },
      after: { type: 'paragraph', text: 'Launch in May', checked: null },
      author: { name: 'Giulia', agent: 'assistant', at: '2026-11-17T10:00:00Z' },
      can_restore: true,
    },
    {
      id: 'second',
      kind: 'added',
      before: null,
      after: { type: 'paragraph', text: 'Book the venue', checked: null },
      author: { name: 'Giulia', agent: 'mcp', at: '2026-11-18T10:00:00Z' },
      can_restore: false,
    },
    {
      id: 'third',
      kind: 'changed',
      before: { type: 'paragraph', text: 'Order supplies', checked: null },
      after: { type: 'paragraph', text: 'Order supplies', checked: null },
      author: { name: null, agent: null, at: '2026-11-18T10:00:00Z' },
      can_restore: false,
    },
    {
      id: 'fourth',
      kind: 'same',
      before: { type: 'paragraph', text: 'Send invitations', checked: null },
      after: { type: 'paragraph', text: 'Send invitations', checked: null },
      author: null,
      can_restore: false,
    },
  ],
}

function Comparison() {
  const revisions = useRevisions('page')
  return (
    <RevisionComparison
      pageId="page"
      canEdit
      revisions={revisions}
      selection={{ from: source.id, to: null }}
      onSelectionChange={() => undefined}
    />
  )
}

afterEach(() => vi.unstubAllGlobals())

it('highlights and attributes changes inline and confirms a versioned restore', async () => {
  await i18n.changeLanguage('en')
  vi.stubGlobal('matchMedia', () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }))
  const post = vi.fn()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const { pathname } = new URL(request.url)
      if (request.method === 'POST') {
        post(pathname, await request.json())
        return new Response(null, { status: 204 })
      }
      return Response.json(pathname.endsWith('revision-comparison') ? comparison : [source])
    }),
  )
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const user = userEvent.setup()
  render(
    <QueryClientProvider client={queryClient}>
      <Comparison />
    </QueryClientProvider>,
  )

  const list = await screen.findByRole('list', { name: 'Compared blocks' })
  expect(within(list).getByText('April').tagName).toBe('DEL')
  expect(within(list).getByText('May').tagName).toBe('INS')
  expect(within(list).getByText(/by the assistant on behalf of Giulia/)).toBeVisible()
  expect(within(list).getByText(/by Giulia via an agent/)).toBeVisible()
  const formatting = within(list).getByText('Order supplies').closest('li')!
  expect(within(formatting).getByText('Block formatting or settings changed')).toBeVisible()
  expect(within(formatting).getByText('Unknown author')).toBeVisible()
  const unchanged = within(list).getByText('Send invitations').closest('li')!
  expect(unchanged).toHaveTextContent(/^Send invitations$/)
  expect(screen.getByText('2 changed')).toBeVisible()
  expect(screen.queryByRole('radio', { name: 'Side by side' })).toBeNull()

  await user.click(within(list).getByRole('button', { name: 'Restore this block' }))
  const confirmation = screen.getByRole('dialog', { name: 'Restore this block' })
  expect(post).not.toHaveBeenCalled()
  await user.click(within(confirmation).getByRole('button', { name: 'Restore' }))
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith('/api/v1/pages/page/revisions/older/restore-block', {
      block_id: 'first',
      base_version: 3,
    }),
  )
})
