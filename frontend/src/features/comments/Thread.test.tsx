import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import type { Comment, CommentThread } from './api'
import { ThreadView } from './Thread'

const drafts = vi.hoisted(() => new Map<string, HTMLElement>())
vi.mock('./CommentsContext', () => ({
  useComments: () => ({
    drafts,
    workspace: { id: 'workspace' },
    page: { id: 'page' },
    startWriting: () => {},
    me: { id: 'me', name: 'Me' },
    mentionable: [],
    references: { users: [], pages: [], items: [] },
    replyRequest: null,
    editor: null,
    isOrphaned: () => false,
  }),
}))

const comment = (id: string, fields: Partial<Comment>): Comment => ({
  id,
  thread_id: 't1',
  author: { id: 'ada', name: 'Ada' } as Comment['author'],
  body: [{ type: 'text', text: `Comment ${id}`, marks: [] }],
  deleted: false,
  edited_at: null,
  created_at: '2026-12-07T10:00:00Z',
  reactions: [],
  agent: null,
  agent_client: null,
  can_edit: false,
  can_delete: false,
  origin: null,
  ...fields,
})

const thread = (comments: Comment[]): CommentThread => ({
  id: 't1',
  target_type: 'page',
  target_id: 'page',
  anchored: false,
  block_id: null,
  quote: null,
  detached: false,
  status: 'open',
  can_resolve: false,
  suggestion: null,
  comment_count: comments.length,
  comments,
  more_comments: false,
  created_at: '2026-12-07T10:00:00Z',
  created_by: null,
  last_activity_at: '2026-12-07T10:00:00Z',
  resolved_at: null,
  resolved_by: null,
})

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

it('marks what an agent wrote for its author, and only that', () => {
  const queries = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false, enabled: false } },
  })
  render(
    <QueryClientProvider client={queries}>
      <TooltipProvider>
        <Toaster>
          <ThreadView
            variant="panel"
            active
            thread={thread([
              comment('c1', { agent: 'mcp', agent_client: 'Desk client' }),
              comment('c2', {}),
              comment('c3', { agent: 'token', agent_client: 'Nightly sync' }),
            ])}
          />
        </Toaster>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  const [byAgent, byHand, byToken] = screen.getAllByRole('article')
  expect(byAgent).toHaveTextContent('via an agent')
  expect(within(byAgent!).getByText('via an agent')).toHaveAttribute(
    'title',
    'Written by an agent through MCP (Desk client)',
  )
  expect(byHand).not.toHaveTextContent('via an agent')
  // Through the API with an access token, not through MCP.
  expect(within(byToken!).getByText('via an agent')).toHaveAttribute(
    'title',
    'Written by an agent through the API, with the access token “Nightly sync”',
  )
})

it('names who wrote a comment where it was brought in from, and never as a member', () => {
  const queries = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false, enabled: false } },
  })
  const { container } = render(
    <QueryClientProvider client={queries}>
      <TooltipProvider>
        <Toaster>
          <ThreadView
            variant="panel"
            active
            thread={thread([
              comment('c1', { author: null, origin: { author: 'Charles B' } }),
              comment('c2', { author: null }),
            ])}
          />
        </Toaster>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  const [there, gone] = screen.getAllByRole('article')
  expect(there).toHaveAccessibleName('Comment by Charles B')
  expect(within(there!).getByText('from the import')).toBeVisible()
  // Neither a picture nor the initials a member has.
  expect(there).not.toHaveTextContent('CB')
  expect(gone).toHaveTextContent('Former member')
  expect(gone).not.toHaveTextContent('from the import')
  expect(container.querySelector('a')).toBeNull()
})

it.each([
  ['a reply', 'Reply', {}],
  ['a correction', 'Edit comment', { can_edit: true }],
])('keeps %s half written from the margin to the panel', async (_, label, fields) => {
  drafts.clear()
  const queries = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false, enabled: false } },
  })
  const view = (variant: 'rail' | 'panel') => (
    <QueryClientProvider client={queries}>
      <TooltipProvider>
        <Toaster>
          <ThreadView
            key={variant}
            variant={variant}
            active
            thread={thread([comment('c1', fields)])}
          />
        </Toaster>
      </TooltipProvider>
    </QueryClientProvider>
  )
  const { rerender } = render(view('rail'))
  if (label !== 'Reply') {
    await userEvent.click(screen.getByRole('button', { name: 'More actions' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Edit' }))
  }
  const box = await screen.findByRole('textbox', { name: label })
  box.textContent = 'Only in winter'
  fireEvent.input(box)
  rerender(view('panel'))
  expect(screen.getByRole('textbox', { name: label })).not.toBe(box)
  expect(screen.getByRole('textbox', { name: label })).toHaveTextContent('Only in winter')
})
