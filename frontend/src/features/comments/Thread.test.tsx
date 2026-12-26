import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import type { Comment, CommentThread } from './api'
import { ThreadView } from './Thread'

vi.mock('./CommentsContext', () => ({
  useComments: () => ({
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
