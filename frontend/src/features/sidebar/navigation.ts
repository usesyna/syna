import { useRealtime } from '@/api/RealtimeProvider'
import { RESYNC } from '@/api/realtime'
import { notificationKeys } from '@/features/notifications/api'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import { useEffect } from 'react'
import { queryKeys, useProjectNames } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { conversationKeys } from '@/features/conversations/api'
import type { Conversation } from '@/features/conversations/api'
import { othersOf, peerOf } from '@/features/conversations/names'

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

/** Only the home workspace's permission-checked list supplies a conversation and its unread count. */
export function sidebarThreads(
  workspaces: Workspace[],
  conversations: Conversation[],
  favourites: Set<string>,
  directories: Map<string, DirectoryEntry[]>,
  me: string,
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
        ? workspaces.filter(
            (w) =>
              w.id === workspace.id ||
              peers.every((id) => directories.get(w.id)?.some((person) => person.user_id === id)),
          )
        : [workspace]
    if (solo && !common.some((w) => w.id === solo)) continue
    const key = peer ?? c.id
    const unread = c.membership.unread_count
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

function useSidebarSection(
  section: 'navigation' | 'conversations',
  me: string,
  solo?: string,
  current?: string,
) {
  return useQuery({
    queryKey: ['sidebar', 'contents', section, me, solo, current],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/me/sidebar/contents', {
          params: { query: { workspace_id: solo, conversation_id: current, section } },
          signal,
        }),
      ),
    staleTime: 30_000,
  })
}

export function useSidebarData(me: string, solo?: string, current?: string) {
  const navigation = useSidebarSection('navigation', me, solo)
  const live = useSidebarSection('conversations', me, solo, current)
  return {
    data: navigation.data &&
      live.data && {
        ...navigation.data,
        conversations: live.data.conversations,
        participants: live.data.participants,
      },
    isFetching: navigation.isFetching || live.isFetching,
    isPending: navigation.isPending || live.isPending,
    isSuccess: navigation.isSuccess && live.isSuccess,
    isError: navigation.isError || live.isError,
    error: navigation.error ?? live.error,
    refetch: () => Promise.all([navigation.refetch(), live.refetch()]),
  }
}

export function useSidebarContents(
  workspaces: Workspace[],
  me: string,
  solo?: string,
  current?: string,
) {
  const client = useQueryClient()
  function refreshAccess(workspaceId?: string) {
    for (const queryKey of [
      ['home'],
      ['inbox'],
      ['tasks'],
      ['memory'],
      ['project-directory'],
      ['sidebar', 'contents'],
      workspaceId ? queryKeys.projects(workspaceId) : ['workspaces'],
      workspaceId ? conversationKeys.list(workspaceId) : ['messaging', 'list'],
      ['favourites'],
      notificationKeys.counts,
    ])
      void client.resetQueries({ queryKey })
    void client.invalidateQueries({ queryKey: queryKeys.me })
  }
  useRealtime<{ workspace_id: string }>('access.changed', (event) =>
    refreshAccess(event.workspace_id),
  )
  useRealtime(RESYNC, () => refreshAccess())
  const refresh = () => client.invalidateQueries({ queryKey: ['sidebar', 'contents'] })
  const refreshLive = () =>
    client.invalidateQueries({ queryKey: ['sidebar', 'contents', 'conversations'] })
  useRealtime('message.created', refreshLive)
  useRealtime('message.deleted', refreshLive)
  useRealtime('conversation.updated', refresh)
  useRealtime('read.updated', refreshLive)
  useRealtime('preferences.updated', refresh)
  useRealtime('conversation.created', refresh)
  useRealtime('membership.added', refresh)
  useRealtime('membership.removed', refresh)
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>
    let navigationChanged = false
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
        clearTimeout(timer)
        timer = setTimeout(() => {
          void client.invalidateQueries({
            queryKey: navigationChanged
              ? ['sidebar', 'contents']
              : ['sidebar', 'contents', 'conversations'],
          })
          navigationChanged = false
        }, 100)
      }
    })
    return () => {
      stop()
      clearTimeout(timer)
    }
  }, [client])
  const query = useSidebarData(me, solo, current)
  const names = useProjectNames()
  const directories = new Map<string, DirectoryEntry[]>()
  for (const person of query.data?.participants ?? []) {
    const people = directories.get(person.workspace_id) ?? []
    people.push(person)
    directories.set(person.workspace_id, people)
  }
  const live = query.data?.conversations ?? []
  const stars = (query.data?.favourites ?? []).flatMap((item) => {
    const workspace = workspaces.find((w) => w.id === item.workspace_id)
    return workspace
      ? [{ workspace, item, conversation: live.find((c) => c.id === item.target_id) }]
      : []
  })
  const threads = sidebarThreads(
    workspaces,
    live,
    new Set(stars.filter((s) => s.item.kind === 'conversation').map((s) => s.item.target_id)),
    directories,
    me,
    solo,
  )
  return {
    projects: names(query.data?.projects ?? []).filter((p) =>
      workspaces.some((w) => w.id === p.workspace_id),
    ),
    complete: query.isSuccess,
    pending: query.isPending,
    failed: query.isError,
    retry: () => void query.refetch(),
    favourites: stars.filter(
      ({ item }) =>
        item.kind !== 'conversation' ||
        threads.some((thread) => thread.ids.includes(item.target_id)),
    ),
    threads,
    directories,
    waiting: new Set(
      live
        .filter((c) => !c.archived_at && !c.membership?.muted && c.membership?.unread_count)
        .map((c) => c.workspace_id),
    ),
  }
}
