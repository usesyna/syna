import { describe, expect, it } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import type { Conversation } from '@/features/conversations/api'
import { createWorkspaces } from './CreateDestination'
import { sidebarThreads } from './navigation'

const space = (id: string, role: Workspace['role'] = 'editor') =>
  ({ id, role, clearance_rank: 10, kind: 'company' }) as Workspace
const direct = (id: string, workspace_id: string, unread_count: number) =>
  ({
    id,
    workspace_id,
    kind: 'direct',
    participant_ids: ['me', 'peer'],
    created_at: id,
    membership: { unread_count },
  }) as Conversation

describe('sidebar scope', () => {
  const a = space('a', 'admin'),
    b = space('b'),
    guest = space('g', 'guest')
  it('combines readable direct conversations by person and excludes an inaccessible origin', () => {
    const sources = [direct('1', 'a', 2), direct('2', 'b', 3), direct('3', 'unknown', 100)]
    const entries = sidebarThreads([a, b, guest], sources, new Set(['1']), new Map(), 'me')
    expect(entries).toHaveLength(1)
    expect(entries[0]).toMatchObject({
      conversation: { id: '2' },
      favourite: true,
      unread: 5,
      common: [a, b],
    })
    expect(sidebarThreads([a, b, guest], sources, new Set(), new Map(), 'me', 'g')).toEqual([])
  })
  it('lists a direct conversation in another shared workspace and keeps channels in their own', () => {
    const dm = direct('1', 'a', 1)
    const channel = { ...direct('2', 'a', 4), kind: 'channel' as const }
    const entries = sidebarThreads(
      [a, b],
      [dm, channel],
      new Set(),
      new Map([['b', [{ user_id: 'peer', name: 'Peer' }]]]),
      'me',
      'b',
    )
    expect(entries.map((e) => e.conversation.id)).toEqual(['1'])
    expect(entries[0]?.common).toEqual([a, b])
  })
  it('only offers writable destinations appropriate to the kind', () => {
    const personal = { ...a, id: 'p', kind: 'personal' as const }
    const projects = [a, b, guest, personal].map(
      (w) =>
        ({
          workspace_id: w.id,
          default_level_rank: 10,
          role: w === b ? 'viewer' : 'editor',
        }) as Project,
    )
    expect(createWorkspaces('page', [a, b, guest, personal], projects)).toEqual([a, personal])
    expect(createWorkspaces('channel', [a, b, guest, personal], projects)).toEqual([a])
    expect(createWorkspaces('project', [a, b, guest, personal], projects)).toEqual([a, personal])
  })
})
