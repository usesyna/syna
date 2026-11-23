import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef } from 'react'
import { api, isApiError, unwrap } from '@/api/client'
import { useMe } from '@/api/hooks'
import type { ReplayAction } from '@/features/databases/undoOffer'
import { guardHistoryAccount, guardHistoryResponse, historyOwnerKey } from '@/lib/historyOwner'
import { EMPTY_LAYOUT } from './layout'
import type { SidebarLayout } from './layout'

export interface SavedLayout {
  layout: SidebarLayout
  /** Null while the person uses the default sidebar. */
  updated_at: string | null
}

export const sidebarKeys = {
  layout: (workspaceId: string, account?: string) =>
    ['sidebar', 'layout', workspaceId, account] as const,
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

async function storeLayout(
  scope: string,
  layout: SidebarLayout | null,
  expected: string | null,
): Promise<SavedLayout> {
  const path = { workspace_id: scope }
  if (!layout) {
    const query = { expected_updated_at: expected ?? undefined }
    await unwrap(
      scope === 'all'
        ? api.DELETE('/api/v1/me/sidebar', { params: { query } })
        : api.DELETE('/api/v1/workspaces/{workspace_id}/sidebar', { params: { path, query } }),
    )
    return DEFAULT
  }
  const body = { layout, expected_updated_at: expected }
  return unwrap(
    scope === 'all'
      ? api.PUT('/api/v1/me/sidebar', { body })
      : api.PUT('/api/v1/workspaces/{workspace_id}/sidebar', { params: { path }, body }),
  )
}

/**
 * The person's own sidebar in a workspace, and how to change it. Changes show at
 * once and are saved shortly after in one request; a failed save puts back what
 * the server has and calls `onFailed`.
 */
export function useSidebarLayout(workspaceId: string | undefined) {
  const queryClient = useQueryClient()
  const account = useMe().data?.user.id
  const query = useQuery({
    queryKey: sidebarKeys.layout(workspaceId ?? '', account),
    queryFn: () => fetchLayout(workspaceId!),
    enabled: Boolean(workspaceId && account),
    staleTime: 60_000,
  })
  // A scope keeps its own debounce and serial writes even while switching modes.
  const writes = useRef(
    new Map<
      string,
      {
        confirmed: SavedLayout
        sequence: number
        tail: Promise<void>
        cancelPending?: () => void
        flush?: () => void
      }
    >(),
  )
  const revisions = useRef(new Map<string, Map<string, string>>())
  const scope = historyOwnerKey(queryClient, workspaceId)
  useEffect(() => {
    const lanes = writes.current
    return () => lanes.get(scope)?.flush?.()
  }, [scope, workspaceId])

  const save = useCallback(
    (
      update: SidebarLayout | ((current: SidebarLayout) => SidebarLayout) | null,
      onFailed: (error: unknown) => void,
      revert?: { expected: SavedLayout },
    ) => {
      if (!workspaceId) return
      const sameAccount = guardHistoryAccount(queryClient)
      const key = sidebarKeys.layout(workspaceId, account)
      const current = queryClient.getQueryData<SavedLayout>(key) ?? DEFAULT
      if (
        revert &&
        (writes.current.has(scope) || current.updated_at !== revert.expected.updated_at)
      )
        return
      const next = typeof update === 'function' ? update(current.layout) : update
      const lane = writes.current.get(scope) ?? {
        confirmed: current,
        sequence: 0,
        tail: Promise.resolve(),
        cancelPending: undefined,
      }
      writes.current.set(scope, lane)
      const sequence = ++lane.sequence
      lane.cancelPending?.()
      lane.cancelPending = lane.flush = undefined
      void queryClient.cancelQueries({ queryKey: key })
      queryClient.setQueryData<SavedLayout>(
        key,
        next
          ? { layout: next, updated_at: current.updated_at ?? new Date().toISOString() }
          : DEFAULT,
      )

      const persisted = new Promise<{ previous: SavedLayout; saved: SavedLayout } | null>(
        (resolve) => {
          const persist = () => {
            lane.cancelPending = lane.flush = undefined
            lane.tail = lane.tail.then(async () => {
              if (sequence !== lane.sequence) {
                resolve(null)
                return
              }
              let saved: SavedLayout | null = null
              const previous = lane.confirmed
              try {
                if (!sameAccount()) return
                const expected = revert
                  ? revert.expected.updated_at
                  : next
                    ? lane.confirmed.updated_at
                    : null
                saved = await storeLayout(workspaceId, next, expected)
                if (!sameAccount()) {
                  saved = null
                  return
                }
                lane.confirmed = saved
              } catch (error) {
                if (!sameAccount()) return
                if (isApiError(error, 409)) {
                  // A later write from this tab must also use the last revision it knew.
                  if (sequence === lane.sequence)
                    void queryClient.invalidateQueries({ queryKey: key })
                }
                if (sequence === lane.sequence) onFailed(error)
              } finally {
                if (sequence === lane.sequence) {
                  if (sameAccount()) queryClient.setQueryData(key, lane.confirmed)
                  writes.current.delete(scope)
                }
                resolve(saved ? { previous, saved } : null)
              }
            })
          }
          if (next && !revert) {
            const timer = setTimeout(persist, SAVE_DELAY)
            lane.flush = () => {
              clearTimeout(timer)
              persist()
            }
            lane.cancelPending = () => {
              clearTimeout(timer)
              resolve(null)
            }
          } else persist()
        },
      )
      return persisted
    },
    [account, queryClient, scope, workspaceId],
  )

  const change = useCallback(
    (next: SidebarLayout | null, onFailed: (error: unknown) => void): ReplayAction => {
      const scope = historyOwnerKey(queryClient, workspaceId)
      const initial = save(next, onFailed)
      const replay =
        (expected: SavedLayout, target: SavedLayout): ReplayAction =>
        async () => {
          const aliases = revisions.current.get(scope) ?? new Map<string, string>()
          revisions.current.set(scope, aliases)
          const at = expected.updated_at
          const applied = await save(target.updated_at ? target.layout : null, () => {}, {
            expected: { ...expected, updated_at: at && (aliases.get(at) ?? at) },
          })
          if (!applied) return false
          if (target.updated_at && applied.saved.updated_at) {
            aliases.set(target.updated_at, applied.saved.updated_at)
            if (aliases.size > 100) aliases.delete(aliases.keys().next().value!)
          }
          return replay(target, expected)
        }
      return async () => {
        const isCurrent = guardHistoryResponse(queryClient)
        const applied = await initial
        return applied && isCurrent() ? replay(applied.saved, applied.previous)() : false
      }
    },
    [queryClient, save, workspaceId],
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
    reset: (onFailed: (error: unknown) => void) => change(null, onFailed),
  }
}
