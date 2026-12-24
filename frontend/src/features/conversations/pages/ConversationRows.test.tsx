import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import i18n from '@/i18n'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import type { ShellPageValue } from '@/features/shell/WorkspaceContext'
import type { Conversation } from '../api'
import type { PeopleDirectory } from '../people'
import { ConversationRows } from './ConversationRows'

const ME = 'u-me'
const acme = { id: 'w-acme', slug: 'acme', name: 'Acme', icon: null, role: 'editor' }
const other = { id: 'w-other', slug: 'other', name: 'Partners', icon: '🤝', role: 'viewer' }

function conversation(fields: Partial<Conversation>): Conversation {
  return {
    id: 'c',
    workspace_id: acme.id,
    kind: 'channel',
    is_private: false,
    project_id: null,
    level_rank: null,
    name: null,
    topic: '',
    description: '',
    exclude_from_memory: false,
    show_in_all_workspaces: false,
    participant_ids: null,
    participants: null,
    created_by_id: null,
    created_at: '2026-11-20T10:00:00Z',
    archived_at: null,
    last_seq: 0,
    last_message_at: null,
    membership: null,
    can_manage: null,
    ...fields,
  } as Conversation
}

// The people of Acme: Bea is not one of them, so her name comes with the conversation.
const people = {
  me: ME,
  workspaceSlug: acme.slug,
  name: (id: string | null | undefined) => (id === ME ? 'Me' : undefined),
  presence: () => 'offline',
  paused: () => null,
  timeZone: () => null,
  status: () => null,
} as unknown as PeopleDirectory

function renderRows(conversations: Conversation[]) {
  const client = new QueryClient()
  client.setQueryData(queryKeys.me, { user: { id: ME }, workspaces: [acme, other] })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ShellPageContext.Provider
          value={{ workspace: acme as unknown as Workspace } as ShellPageValue}
        >
          <ConversationRows
            conversations={conversations}
            people={people}
            projectName={(id) => (id === 'p-general' ? 'General' : undefined)}
          />
        </ShellPageContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('ConversationRows', () => {
  afterEach(() => void i18n.changeLanguage('en'))

  it('marks a conversation of another workspace with it and opens it there', () => {
    renderRows([
      conversation({ id: 'c-here', name: 'launch', project_id: 'p-general' }),
      conversation({
        id: 'c-direct',
        workspace_id: other.id,
        kind: 'direct',
        is_private: true,
        participant_ids: [ME, 'u-bea'],
        participants: [
          { user_id: ME, name: 'Me', avatar_url: null },
          { user_id: 'u-bea', name: 'Bea Partner', avatar_url: null },
        ],
      }),
      conversation({
        id: 'c-shown',
        workspace_id: other.id,
        name: 'partners',
        project_id: 'p-elsewhere',
        show_in_all_workspaces: true,
      }),
    ])

    const here = screen.getByRole('link', { name: /#launch/ })
    expect(here).toHaveAttribute('href', '/messages/c-here')
    expect(within(here).getByText('General')).toBeInTheDocument()
    expect(within(here).queryByText('Partners')).not.toBeInTheDocument()

    // Named by its people, whom Acme does not know, under the workspace it belongs to.
    const direct = screen.getByRole('link', { name: /Bea Partner/ })
    expect(direct).toHaveAttribute('href', '/messages/c-direct')
    expect(within(direct).getByText('Partners')).toBeInTheDocument()

    // A channel of another workspace names that workspace, never a project.
    const shown = screen.getByRole('link', { name: /#partners/ })
    expect(shown).toHaveAttribute('href', '/messages/c-shown')
    expect(within(shown).getByText('Partners')).toBeInTheDocument()
  })
})
