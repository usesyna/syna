import { useRealtime } from '@/api/RealtimeProvider'
import { RESYNC } from '@/api/realtime'
import { notificationKeys } from '@/features/notifications/api'
import { useQueries, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import { projectQuery, queryKeys, useProjectNames } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { conversationKeys, fetchConversations } from '@/features/conversations/api'
import type { Conversation } from '@/features/conversations/api'
import { othersOf, peerOf } from '@/features/conversations/names'
import { favouriteKeys, fetchFavourites } from './favouritesApi'
import { favouriteKey } from './favourites'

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

export function useSidebarContents(workspaces: Workspace[], me: string, solo?: string) {
  const client = useQueryClient()
  function refreshAccess(workspaceId: string) {
    // Drop the previous scope's projections while the server recomputes them.
    for (const queryKey of [
      ['home'],
      ['inbox'],
      ['tasks'],
      ['memory', 'item'],
      ['project-directory'],
      queryKeys.projects(workspaceId),
      conversationKeys.list(workspaceId),
      ['favourites'],
      ['sidebar', 'directory', workspaceId],
      notificationKeys.counts,
    ]) {
      void client.resetQueries({ queryKey })
    }
    void client.invalidateQueries({ queryKey: queryKeys.me })
  }
  useRealtime<{ workspace_id: string }>('access.changed', (event) =>
    refreshAccess(event.workspace_id),
  )
  useRealtime(RESYNC, () => {
    void client.resetQueries({ queryKey: ['home'] })
    void client.resetQueries({ queryKey: ['inbox'] })
    void client.resetQueries({ queryKey: ['tasks'] })
    void client.resetQueries({ queryKey: ['memory', 'item'] })
    void client.resetQueries({ queryKey: ['project-directory'] })
    void client.resetQueries({ queryKey: ['favourites'] })
    void client.invalidateQueries({ queryKey: queryKeys.me })
    for (const queryKey of [['workspaces'], ['sidebar', 'directory']])
      void client.invalidateQueries({ queryKey })
  })
  const members = workspaces.filter((w) => w.role !== 'guest' && (!solo || w.id === solo))
  const select = useProjectNames()
  const projects = useQueries({ queries: members.map((w) => ({ ...projectQuery(w.id), select })) })
  const favourites = useQueries({
    queries: members.map((w) => ({
      queryKey: favouriteKeys.list(w.id),
      queryFn: () => fetchFavourites(w.id),
      staleTime: 30_000,
    })),
  })
  const company = workspaces.filter((w) => w.kind === 'company')
  const conversations = useQueries({
    queries: company.map((w) => ({
      queryKey: conversationKeys.list(w.id),
      queryFn: () => fetchConversations(w.id, true),
      staleTime: 30_000,
    })),
  })
  const live = conversations.flatMap((q, i) =>
    q.isSuccess ? q.data.filter((c) => c.workspace_id === company[i]!.id) : [],
  )
  const needNames = live.some((c) => c.kind !== 'channel' && !c.archived_at)
  const directoryQueries = useQueries({
    queries: company.map((w) => ({
      queryKey: ['sidebar', 'directory', w.id, w.role],
      enabled: needNames,
      staleTime: 30_000,
      queryFn: async (): Promise<DirectoryEntry[]> => {
        const params = { path: { workspace_id: w.id } }
        if (w.role === 'guest')
          return unwrap(api.GET('/api/v1/workspaces/{workspace_id}/contacts', { params }))
        const people = await unwrap(
          api.GET('/api/v1/workspaces/{workspace_id}/members', { params }),
        )
        return people.filter((p) => p.status === 'active' && p.account_active)
      },
    })),
  })
  const directories = new Map(
    company.map((w, i) => [
      w.id,
      directoryQueries[i]!.isSuccess ? (directoryQueries[i]!.data ?? []) : [],
    ]),
  )
  const seen = new Set<string>()
  const stars = favourites.flatMap((q, i) =>
    q.isSuccess
      ? q.data.flatMap((item) => {
          const workspace = item.workspace_id
            ? workspaces.find((w) => w.id === item.workspace_id)
            : members[i]
          const key = favouriteKey(item)
          if (
            !workspace ||
            seen.has(key) ||
            (solo && item.kind !== 'conversation' && workspace.id !== solo)
          )
            return []
          seen.add(key)
          return [{ item, workspace }]
        })
      : [],
  )
  const threads = sidebarThreads(
    workspaces,
    live,
    new Set(stars.filter((s) => s.item.kind === 'conversation').map((s) => s.item.target_id)),
    directories,
    me,
    solo,
  )
  return {
    projects: projects.flatMap((q) => (q.isSuccess ? q.data : [])),
    complete: projects.every((q) => q.isSuccess),
    pending: projects.some((q) => q.isPending),
    failed: projects.some((q) => q.isError),
    retry: () =>
      projects.forEach((q) => {
        if (q.isError) void q.refetch()
      }),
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
