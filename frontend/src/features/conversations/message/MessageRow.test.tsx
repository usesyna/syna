import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { TOUCH } from '@/lib/useMediaQuery'
import type { MessageActions } from '../actions'
import type { Conversation } from '../api'
import type { PeopleDirectory } from '../people'
import type { TimelineMessage } from '../timeline'
import { MessageRow } from './MessageRow'

vi.mock('../groups', () => ({ useMentionGroups: () => ({ data: [] }) }))
vi.mock('@/features/shell/WorkspaceContext', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useCurrentWorkspace: () => ({ id: 'w', slug: 'w', role: 'owner' }) as Workspace,
}))
vi.mock('./MessageBody', () => ({ MessageBody: ({ body }: { body: string }) => <p>{body}</p> }))

const actions = { react: vi.fn(), save: vi.fn(), pin: vi.fn() }

function show({ readOnly = false } = {}) {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <TooltipProvider>
        <MemoryRouter>
          <MessageRow
            message={
              {
                id: 'm',
                conversation_id: 'c',
                author_id: 'ada',
                author_kind: 'person',
                body: 'The crane is free.',
                created_at: '2026-12-26T09:00:00Z',
                mentions: [],
                reactions: [],
                attachments: [],
                previews: [],
                link_previews: [],
              } as unknown as TimelineMessage
            }
            grouped={false}
            editing={false}
            onEditingChange={vi.fn()}
            context={{
              conversation: { id: 'c', workspace_id: 'w', kind: 'channel' } as Conversation,
              people: {
                me: 'ada',
                people: [],
                name: () => 'Ada',
                person: () => undefined,
                bot: () => undefined,
                presence: () => 'offline',
                status: () => null,
                paused: () => null,
              } as unknown as PeopleDirectory,
              actions: actions as unknown as MessageActions,
              channels: [],
              savedIds: new Set(),
              linkTo: () => '/',
              say: vi.fn(),
              readOnly,
            }}
          />
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return screen.getByRole('article')
}

beforeEach(() => {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query === TOUCH,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

test('on touch the text gives way to a long press only where there are actions', () => {
  expect(show().className).toContain('select-none')
  cleanup()
  expect(show({ readOnly: true }).className).not.toContain('select-none')
})

test('on touch the shortcut to react opens the emoji of the sheet', async () => {
  const user = userEvent.setup()
  const row = show()
  row.focus()
  await user.keyboard('+')
  expect(await screen.findByLabelText('Search emoji', { selector: 'input' })).toHaveFocus()
})
