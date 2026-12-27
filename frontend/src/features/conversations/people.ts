import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { useMe } from '@/api/hooks'
import { activeUntil } from '@/features/account/status/api'
import { isGuest } from '@/features/guests/access'
import { useContacts } from '@/features/guests/api'
import type { Contact } from '@/features/guests/api'
import { useBots } from '@/features/bots/api'
import type { Bot } from '@/features/bots/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useDeletedPeople, usePeople, usePresence } from './api'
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
  /** When the person's pause of notifications ends, while it runs. */
  paused: (userId: string) => string | null
  /** Where the person's device says they are, when it said it. */
  timeZone: (userId: string) => string | null
}

/** The contacts of a guest in the shape of the member list: what they have is a name and a role. */
function asPeople(query: { data?: Contact[]; isPending: boolean }) {
  return {
    isPending: query.isPending,
    data: query.data?.map((contact): WorkspaceMember => ({
      user_id: contact.user_id,
      name: contact.name,
      avatar_url: contact.avatar_url,
      email: '',
      role: contact.is_guest ? 'guest' : 'viewer',
      status: 'active',
      account_active: true,
      all_projects: true,
      is_external: false,
      // A guest adds no one to anything: no level gets in the way.
      clearance_rank: Number.MAX_SAFE_INTEGER,
      joined_at: '',
    })),
  }
}

function asPresence(query: { data?: Contact[] }) {
  return {
    data: query.data?.map((contact): PresenceEntry => ({
      user_id: contact.user_id,
      presence: contact.presence,
      status: contact.status,
      notifications_paused_until: contact.notifications_paused_until,
      time_zone: null,
    })),
  }
}

/** Names, presence and statuses of the people of the current workspace. */
export function usePeopleDirectory(): PeopleDirectory {
  const { t } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  const me = useMe().data!.user
  // A guest sees only the people they share a conversation with, from their contacts.
  const guest = isGuest(workspace)
  const members = usePeople(guest ? undefined : workspace.id)
  const everyone = usePresence(guest ? undefined : workspace.id)
  const contacts = useContacts(guest ? workspace.id : undefined)
  const people = guest ? asPeople(contacts) : members
  const presence = guest ? asPresence(contacts) : everyone
  const bots = useBots(workspace.id)
  const deleted = useDeletedPeople(workspace.id).data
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
            (userId === me.id ? me.name : undefined) ??
            (deleted?.includes(userId) ? t('people.deletedAccount') : undefined))
          : undefined,
      person: (userId) => byId.get(userId),
      bot: (userId) => (userId ? botById.get(userId) : undefined),
      presence: (userId) => live.get(userId)?.presence ?? 'offline',
      status: (userId) => {
        const status = live.get(userId)?.status ?? null
        // A status past its end is gone, even before the next refresh says so.
        return status?.expires_at && Date.parse(status.expires_at) < Date.now() ? null : status
      },
      paused: (userId) => activeUntil(live.get(userId)?.notifications_paused_until),
      timeZone: (userId) => live.get(userId)?.time_zone ?? null,
    }
  }, [
    people.data,
    people.isPending,
    presence.data,
    bots.data,
    deleted,
    t,
    me.id,
    me.name,
    workspace.id,
    workspace.slug,
  ])
}
