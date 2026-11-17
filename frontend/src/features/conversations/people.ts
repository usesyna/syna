import { useMemo } from 'react'
import { useMe } from '@/api/hooks'
import { useBots } from '@/features/bots/api'
import type { Bot } from '@/features/bots/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { usePeople, usePresence } from './api'
import type { PresenceEntry, UserStatus, WorkspaceMember } from './api'

export type Presence = PresenceEntry['presence']

export interface PeopleDirectory {
  me: string
  meName: string
  workspaceId: string
  workspaceSlug: string
  /** Everyone in the workspace, active members first by name. */
  people: WorkspaceMember[]
  loading: boolean
  name: (userId: string | null | undefined) => string | undefined
  person: (userId: string) => WorkspaceMember | undefined
  /** The bot account behind a user id, if it is one. */
  bot: (userId: string | null | undefined) => Bot | undefined
  presence: (userId: string) => Presence
  status: (userId: string) => UserStatus | null
}

/** Names, presence and statuses of the people of the current workspace. */
export function usePeopleDirectory(): PeopleDirectory {
  const workspace = useCurrentWorkspace()
  const me = useMe().data!.user
  const people = usePeople(workspace.id)
  const presence = usePresence(workspace.id)
  const bots = useBots(workspace.id)
  return useMemo(() => {
    const byId = new Map(people.data?.map((person) => [person.user_id, person]))
    const live = new Map(presence.data?.map((entry) => [entry.user_id, entry]))
    const botById = new Map(bots.data?.map((bot) => [bot.user_id, bot]))
    const sorted = [...(people.data ?? [])].sort((a, b) => a.name.localeCompare(b.name))
    return {
      me: me.id,
      meName: me.name,
      workspaceId: workspace.id,
      workspaceSlug: workspace.slug,
      people: sorted,
      loading: people.isPending,
      name: (userId) =>
        userId
          ? (byId.get(userId)?.name ??
            botById.get(userId)?.name ??
            (userId === me.id ? me.name : undefined))
          : undefined,
      person: (userId) => byId.get(userId),
      bot: (userId) => (userId ? botById.get(userId) : undefined),
      presence: (userId) => live.get(userId)?.presence ?? 'offline',
      status: (userId) => {
        const status = live.get(userId)?.status ?? null
        // A status past its end is gone, even before the next refresh says so.
        return status?.expires_at && Date.parse(status.expires_at) < Date.now() ? null : status
      },
    }
  }, [
    people.data,
    people.isPending,
    presence.data,
    bots.data,
    me.id,
    me.name,
    workspace.id,
    workspace.slug,
  ])
}
