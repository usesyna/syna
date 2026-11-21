import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import type { PaletteSearchResults } from '@/features/shell/CommandPalette'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import type { ShellPageValue } from '@/features/shell/WorkspaceContext'
import { conversationKeys } from './api'
import type { Conversation } from './api'
import { withConversations } from './PaletteConversations'
import { showsConversations } from './sidebar/groups'

const ME = 'u-me'
const acme = { id: 'w-acme', slug: 'acme', name: 'Acme', icon: null, kind: 'company' }
const mine = { id: 'w-mine', slug: 'mine', name: 'Mine', icon: null, kind: 'personal' }

function conversation(fields: Partial<Conversation>): Conversation {
  return {
    id: 'c',
    workspace_id: acme.id,
    kind: 'channel',
    is_private: false,
    project_id: null,
    level_rank: null,
    name: null,
    show_in_all_workspaces: true,
    participant_ids: null,
    participants: null,
    archived_at: null,
    last_seq: 0,
    last_message_at: null,
    membership: null,
    ...fields,
  } as Conversation
}

const Search = withConversations(() => null)

describe('conversations in a personal workspace', () => {
  it('shows the section only while conversations of other workspaces are listed there', () => {
    const listed = [conversation({ id: 'c-partners', name: 'partners' })]
    expect(showsConversations({ kind: 'company' }, [])).toBe(true)
    expect(showsConversations({ kind: 'personal' }, undefined)).toBe(false)
    expect(showsConversations({ kind: 'personal' }, [])).toBe(false)
    expect(
      showsConversations({ kind: 'personal' }, [{ ...listed[0]!, archived_at: '2026-11-20' }]),
    ).toBe(false)
    expect(showsConversations({ kind: 'personal' }, listed)).toBe(true)
  })

  it('finds them in the palette, opening each in its own workspace', async () => {
    const client = new QueryClient()
    client.setQueryData(queryKeys.me, { user: { id: ME }, workspaces: [acme, mine] })
    client.setQueryData(conversationKeys.list(mine.id), [
      conversation({ id: 'c-partners', name: 'partners' }),
    ])
    const onResults = vi.fn<(results: PaletteSearchResults) => void>()
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <ShellPageContext.Provider
            value={{ workspace: mine as unknown as Workspace } as ShellPageValue}
          >
            <Search query="part" onResults={onResults} />
          </ShellPageContext.Provider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    await waitFor(() =>
      expect(onResults.mock.lastCall?.[0].commands).toEqual([
        expect.objectContaining({ label: '#partners', href: '/messages/c-partners' }),
      ]),
    )
  })
})
