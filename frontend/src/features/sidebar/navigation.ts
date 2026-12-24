import { dropIdleDocuments } from '@/api/documentCache'
import { useRealtime } from '@/api/RealtimeProvider'
import { statusKeys } from '@/features/account/status/api'
import { notificationKeys } from '@/features/notifications/api'
import { forgetBriefingSummaries } from '@/features/home/api'
import { type QueryKey, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import { useEffect, useMemo, useRef, useState } from 'react'
import { queryKeys, useProjectNames } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { conversationKeys } from '@/features/conversations/api'
import type { Conversation } from '@/features/conversations/api'
import { othersOf, peerOf, sharesConversationWorkspace } from '@/features/conversations/names'

export interface SidebarThread {
  conversation: Conversation
  workspace: Workspace
  common: Workspace[]
  favourite: boolean
  ids: string[]
  unread: number
}

interface DirectoryEntry {
  user_id: string
  name: string
}

function unreadMessages(membership: Conversation['membership'], now: number) {
  if (!membership || membership.muted) return 0
  if (membership.muted_until && Date.parse(membership.muted_until) > now) return 0
  return membership.unread_count
}

function useMuteClock(conversations: Conversation[] | undefined) {
  const [now, setNow] = useState(() => Date.now())
  let next = Infinity
  for (const conversation of conversations ?? []) {
    const membership = conversation.membership
    if (conversation.archived_at || membership?.muted || !membership?.muted_until) continue
    const until = Date.parse(membership.muted_until)
    if (until > now) next = Math.min(next, until)
  }
  useEffect(() => {
    if (!Number.isFinite(next)) return
    let timer: ReturnType<typeof setTimeout>
    function schedule() {
      // Browsers clamp larger delays to a signed 32-bit integer.
      timer = setTimeout(
        () => {
          const at = Date.now()
          if (at < next) schedule()
          else setNow(at)
        },
        Math.min(next - Date.now(), 2 ** 31 - 1),
      )
    }
    schedule()
    return () => clearTimeout(timer)
  }, [next])
  return now
}

/** Only the home workspace's permission-checked list supplies a conversation and its unread count. */
export function sidebarThreads(
  workspaces: Workspace[],
  conversations: Conversation[],
  favourites: Set<string>,
  directories: Map<string, DirectoryEntry[]>,
  me: string,
  now: number,
  solo?: string,
) {
  const threads = new Map<string, SidebarThread>()
  const sorted = [...conversations].sort((a, b) =>
    (b.last_message_at ?? b.created_at).localeCompare(a.last_message_at ?? a.created_at),
  )
  for (const c of sorted) {
    const workspace = workspaces.find((w) => w.id === c.workspace_id)
    if (!workspace || c.archived_at || !c.membership) continue
    const peers = othersOf(c, me)
    if (c.kind !== 'channel' && !peers.length) continue
    const peer = c.kind === 'direct' ? peerOf(c, me) : undefined
    const common =
      peer || c.kind === 'group'
        ? workspaces.filter((w) =>
            sharesConversationWorkspace(c, w.id, peers, (id) =>
              directories.get(w.id)?.some((person) => person.user_id === id),
            ),
          )
        : [workspace]
    if (solo && !common.some((w) => w.id === solo)) continue
    const key = peer ?? c.id
    const unread = unreadMessages(c.membership, now)
    const favourite = favourites.has(c.id)
    const existing = threads.get(key)
    if (existing) {
      if (unread && !existing.unread) {
        existing.conversation = c
        existing.workspace = workspace
      }
      existing.ids.push(c.id)
      existing.unread += unread
      existing.favourite ||= favourite
      existing.common = workspaces.filter((w) => existing.common.includes(w) || common.includes(w))
    } else {
      threads.set(key, { conversation: c, workspace, common, favourite, unread, ids: [c.id] })
    }
  }
  return [...threads.values()].sort((a, b) => Number(b.favourite) - Number(a.favourite))
}

export function sidebarSectionQuery(
  section: 'navigation' | 'conversations',
  me: string,
  solo?: string,
  current?: string,
) {
  return {
    queryKey: ['sidebar', 'contents', section, me, solo, current],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/me/sidebar/contents', {
          params: { query: { workspace_id: solo, conversation_id: current, section } },
        }),
      ),
    staleTime: 30_000,
  }
}

export function useSidebarData(me: string, solo?: string, current?: string) {
  const navigation = useQuery(sidebarSectionQuery('navigation', me, solo))
  const live = useQuery(sidebarSectionQuery('conversations', me, solo, current))
  return { navigation, live }
}

export function useSidebarContents(
  workspaces: Workspace[],
  me: string,
  solo?: string,
  current?: string,
) {
  const client = useQueryClient()
  const hasConnected = useRef(false)
  function refreshAccess(workspaceId?: string, projectScopeChanged = true, revoked = true) {
    // When only content changed (trashed, deleted, edited or moved inside its project),
    // who reads what is the same: lists stay on screen while they are read again.
    const refresh = (queryKey: QueryKey) =>
      void (revoked ? client.resetQueries({ queryKey }) : client.invalidateQueries({ queryKey }))
    if (revoked) dropIdleDocuments()
    for (const queryKey of [
      ['home'],
      ['inbox'],
      ['tasks'],
      ['memory'],
      ['project-directory'],
      ['project-activity'],
      ['project-home'],
      ['sidebar', 'contents'],
      ['favourites'],
      notificationKeys.counts,
      // Synced blocks are read through their original page: none is shown again unchecked.
      ['synced-blocks'],
    ])
      refresh(queryKey)
    if (revoked) forgetBriefingSummaries(client)
    // Recheck open documents in place so the route can report a revocation.
    // Inactive documents must be loaded again before they are shown.
    for (const queryKey of [['pages'], ['databases'], ['whiteboards']]) {
      if (revoked) client.removeQueries({ queryKey, type: 'inactive' })
      void client.invalidateQueries({ queryKey })
    }
    const scoped: QueryKey[] = [
      workspaceId ? conversationKeys.list(workspaceId) : ['messaging', 'list'],
    ]
    if (projectScopeChanged)
      scoped.push(workspaceId ? queryKeys.projects(workspaceId) : ['workspaces'])
    for (const queryKey of scoped) refresh(queryKey)
    void client.invalidateQueries({ queryKey: queryKeys.me })
  }
  useRealtime<{ workspace_id: string; project_scope_changed?: boolean; revoked?: boolean }>(
    'access.changed',
    (event) => refreshAccess(event.workspace_id, event.project_scope_changed, event.revoked),
  )
  // A startup cursor makes the first reads and a successful replay overlap.
  useRealtime<{ resumed: boolean }>('hello', ({ resumed }) => {
    if (!resumed || hasConnected.current) refreshAccess()
    if (hasConnected.current) {
      if (resumed) void client.invalidateQueries({ queryKey: ['messaging', 'presence'] })
      void client.invalidateQueries({ queryKey: statusKeys.mine })
    }
    hasConnected.current = true
  })
  const refresh = () => client.invalidateQueries({ queryKey: ['sidebar', 'contents'] })
  const refreshLive = () =>
    client.invalidateQueries({ queryKey: ['sidebar', 'contents', 'conversations'] })
  useRealtime('message.created', refreshLive)
  useRealtime('message.deleted', refreshLive)
  useRealtime('conversation.updated', refresh)
  useRealtime('read.updated', refreshLive)
  useRealtime('preferences.updated', refresh)
  useRealtime('conversation.created', refresh)
  function refreshMembership(data: { user_id: string }, event: { workspace_id: string | null }) {
    if (data.user_id === me) refreshAccess(event.workspace_id ?? undefined)
    else void refresh()
  }
  useRealtime('membership.added', refreshMembership)
  useRealtime('membership.removed', refreshMembership)
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>
    let navigationChanged = false
    let favouritesChanged = false
    const stop = client.getQueryCache().subscribe((event) => {
      if (event.type !== 'updated') return
      const [domain, group] = event.query.queryKey
      if (
        domain !== 'favourites' &&
        !(domain === 'workspaces' && group) &&
        !(domain === 'messaging' && group === 'list')
      )
        return
      if (
        event.action.type === 'invalidate' ||
        (event.action.type === 'success' && event.action.manual)
      ) {
        navigationChanged ||= domain !== 'messaging'
        favouritesChanged ||= domain === 'favourites'
        clearTimeout(timer)
        timer = setTimeout(() => {
          void client.invalidateQueries({
            queryKey: navigationChanged
              ? ['sidebar', 'contents']
              : ['sidebar', 'contents', 'conversations'],
          })
          if (favouritesChanged)
            void client.invalidateQueries({ queryKey: ['global-messages', 'list'] })
          navigationChanged = false
          favouritesChanged = false
        }, 100)
      }
    })
    return () => {
      stop()
      clearTimeout(timer)
    }
  }, [client])
  const { navigation, live } = useSidebarData(me, solo, current)
  const now = useMuteClock(live.data?.conversations)
  const names = useProjectNames()
  const projects = useMemo(
    () =>
      names(navigation.data?.projects ?? []).filter((project) =>
        workspaces.some((workspace) => workspace.id === project.workspace_id),
      ),
    [names, navigation.data?.projects, workspaces],
  )
  const directories = new Map<string, DirectoryEntry[]>()
  for (const person of live.data?.participants ?? []) {
    const people = directories.get(person.workspace_id) ?? []
    people.push(person)
    directories.set(person.workspace_id, people)
  }
  const conversations = live.data?.conversations ?? []
  const stars = (navigation.data?.favourites ?? []).flatMap((item) => {
    const workspace = workspaces.find((w) => w.id === item.workspace_id)
    if (!workspace) return []
    const conversation =
      item.kind === 'conversation' ? conversations.find((c) => c.id === item.target_id) : undefined
    if (item.kind === 'conversation' && item.conversation_kind !== 'channel' && !conversation)
      return []
    return [{ workspace, item, conversation }]
  })
  const threads = sidebarThreads(
    workspaces,
    conversations,
    new Set(stars.filter((s) => s.item.kind === 'conversation').map((s) => s.item.target_id)),
    directories,
    me,
    now,
    solo,
  )
  return {
    projects,
    complete: navigation.isSuccess,
    pending: navigation.isPending,
    failed: navigation.isError,
    retry: () => void navigation.refetch(),
    conversationsError: live.isError,
    conversationsFetching: live.isError && live.isFetching,
    retryConversations: () => void live.refetch(),
    favourites: stars,
    threads,
    directories,
    waiting: new Set(
      conversations
        .filter((c) => !c.archived_at && unreadMessages(c.membership, now))
        .map((c) => c.workspace_id),
    ),
  }
}
