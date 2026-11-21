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
  if (workspaceId === 'all') return unwrap(api.GET('/api/v1/me/sidebar'))
  return unwrap(
    api.GET('/api/v1/workspaces/{workspace_id}/sidebar', {
      params: { path: { workspace_id: workspaceId } },
    }),
  )
}

async function storeLayout(scope: string, layout: SidebarLayout | null): Promise<SavedLayout> {
  const params = { path: { workspace_id: scope } }
  if (!layout) {
    await unwrap(
      scope === 'all'
        ? api.DELETE('/api/v1/me/sidebar')
        : api.DELETE('/api/v1/workspaces/{workspace_id}/sidebar', { params }),
    )
    return DEFAULT
  }
  const body = { layout }
  return unwrap(
    scope === 'all'
      ? api.PUT('/api/v1/me/sidebar', { body })
      : api.PUT('/api/v1/workspaces/{workspace_id}/sidebar', { params, body }),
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
  // A switch of mode can happen while a save is pending. Each scope has its own
  // timer and serial writes, even when the person switches back during a request.
  const writes = useRef(
    new Map<
      string,
      {
        confirmed: SavedLayout
        sequence: number
        tail: Promise<void>
        timer?: ReturnType<typeof setTimeout>
      }
    >(),
  )
  const save = useCallback(
    (
      update: SidebarLayout | ((current: SidebarLayout) => SidebarLayout) | null,
      onFailed: (error: unknown) => void,
    ) => {
      if (!workspaceId) return
      const key = sidebarKeys.layout(workspaceId)
      const current = queryClient.getQueryData<SavedLayout>(key) ?? DEFAULT
      const next = typeof update === 'function' ? update(current.layout) : update
      const lane = writes.current.get(workspaceId) ?? {
        confirmed: current,
        sequence: 0,
        tail: Promise.resolve(),
        timer: undefined,
      }
      writes.current.set(workspaceId, lane)
      const sequence = ++lane.sequence
      clearTimeout(lane.timer)
      void queryClient.cancelQueries({ queryKey: key })
      queryClient.setQueryData<SavedLayout>(
        key,
        next
          ? { layout: next, updated_at: current.updated_at ?? new Date().toISOString() }
          : DEFAULT,
      )
      const persist = () => {
        lane.tail = lane.tail.then(async () => {
          if (sequence !== lane.sequence) return
          try {
            lane.confirmed = await storeLayout(workspaceId, next)
          } catch (error) {
            if (sequence === lane.sequence) onFailed(error)
          }
          if (sequence === lane.sequence) {
            queryClient.setQueryData(key, lane.confirmed)
            writes.current.delete(workspaceId)
          }
        })
      }
      if (next) lane.timer = setTimeout(persist, SAVE_DELAY)
      else persist()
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
    change: save,
    reset: (onFailed: (error: unknown) => void) => save(null, onFailed),
  }
}
