import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useRef } from 'react'
import { api, unwrap } from '@/api/client'
import { EMPTY_LAYOUT } from './layout'
import type { SidebarLayout } from './layout'

export interface SavedLayout {
  layout: SidebarLayout
  /** Null while the person uses the default sidebar. */
  updated_at: string | null
}

export const sidebarKeys = {
  layout: (workspaceId: string) => ['sidebar', 'layout', workspaceId] as const,
}

// Changes made in a quick succession (a few moves, a hide) are saved together.
const SAVE_DELAY = 600

const DEFAULT: SavedLayout = { layout: EMPTY_LAYOUT, updated_at: null }

function fetchLayout(workspaceId: string): Promise<SavedLayout> {
  return unwrap(
    api.GET('/api/v1/workspaces/{workspace_id}/sidebar', {
      params: { path: { workspace_id: workspaceId } },
    }),
  )
}

/**
 * The person's own sidebar in a workspace, and how to change it. Changes show at
 * once and are saved shortly after in one request; a failed save puts back what
 * the server has and calls `onFailed`.
 */
export function useSidebarLayout(workspaceId: string | undefined) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: sidebarKeys.layout(workspaceId ?? ''),
    queryFn: () => fetchLayout(workspaceId!),
    enabled: Boolean(workspaceId),
    staleTime: 60_000,
  })
  // What the server had before the changes waiting to be saved.
  const before = useRef<SavedLayout | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const change = useCallback(
    (
      update: SidebarLayout | ((current: SidebarLayout) => SidebarLayout),
      onFailed: (error: unknown) => void,
    ) => {
      if (!workspaceId) return
      const key = sidebarKeys.layout(workspaceId)
      const current = queryClient.getQueryData<SavedLayout>(key) ?? DEFAULT
      const next = typeof update === 'function' ? update(current.layout) : update
      before.current ??= current
      void queryClient.cancelQueries({ queryKey: key })
      queryClient.setQueryData<SavedLayout>(key, {
        layout: next,
        updated_at: current.updated_at ?? new Date().toISOString(),
      })
      if (timer.current) clearTimeout(timer.current)
      timer.current = setTimeout(() => {
        timer.current = null
        const restore = before.current ?? DEFAULT
        before.current = null
        const body = queryClient.getQueryData<SavedLayout>(key)?.layout ?? next
        unwrap(
          api.PUT('/api/v1/workspaces/{workspace_id}/sidebar', {
            params: { path: { workspace_id: workspaceId } },
            body: { layout: body },
          }),
        ).then(
          (saved) => {
            // Newer changes are waiting: they win over this answer.
            if (!timer.current) queryClient.setQueryData<SavedLayout>(key, saved)
          },
          (error: unknown) => {
            if (timer.current) clearTimeout(timer.current)
            timer.current = null
            before.current = null
            queryClient.setQueryData<SavedLayout>(key, restore)
            onFailed(error)
          },
        )
      }, SAVE_DELAY)
    },
    [queryClient, workspaceId],
  )

  const reset = useCallback(
    (onFailed: (error: unknown) => void) => {
      if (!workspaceId) return
      const key = sidebarKeys.layout(workspaceId)
      if (timer.current) clearTimeout(timer.current)
      timer.current = null
      const restore = before.current ?? queryClient.getQueryData<SavedLayout>(key) ?? DEFAULT
      before.current = null
      queryClient.setQueryData<SavedLayout>(key, DEFAULT)
      unwrap(
        api.DELETE('/api/v1/workspaces/{workspace_id}/sidebar', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ).catch((error: unknown) => {
        queryClient.setQueryData<SavedLayout>(key, restore)
        onFailed(error)
      })
    },
    [queryClient, workspaceId],
  )

  return {
    saved: query.data,
    /** The saved layout is known: changes can be saved without replacing it. */
    ready: query.isSuccess,
    /**
     * Pending until the first answer; `error` once it could not be loaded, and still
     * while it is asked again (the query itself goes back to pending then).
     */
    status: query.isSuccess
      ? ('success' as const)
      : query.errorUpdatedAt > 0
        ? ('error' as const)
        : ('pending' as const),
    retrying: query.isFetching,
    retry: () => void query.refetch(),
    change,
    reset,
  }
}
