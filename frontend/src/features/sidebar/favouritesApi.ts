import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { Query, QueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { api, isApiError, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useToast } from '@/lib/toast'
import { guardHistoryAccount, guardHistoryResponse, historyOwnerKey } from '@/lib/historyOwner'
import type { ReplayAction } from '@/features/databases/undoOffer'
import { favouriteKey, inOrder, isFavourite, refOf, withAdded, withRemoved } from './favourites'
import type { Favourite, FavouriteRef } from './favourites'
import { useSidebarUndo } from './undo'

export const favouriteKeys = {
  list: (workspaceId: string) => ['favourites', workspaceId] as const,
}

// Moves made in a quick succession are saved together, like the sidebar layout.
const SAVE_DELAY = 600

export function fetchFavourites(workspaceId: string): Promise<Favourite[]> {
  return unwrap(
    api.GET('/api/v1/workspaces/{workspace_id}/favourites', {
      params: { path: { workspace_id: workspaceId } },
    }),
  ).then((page) => page.items)
}

/** The person's favourites in a workspace, as far as they can open them now. */
export function useFavourites(workspaceId: string | undefined) {
  return useQuery({
    queryKey: favouriteKeys.list(workspaceId ?? ''),
    queryFn: () => fetchFavourites(workspaceId!),
    enabled: Boolean(workspaceId),
    staleTime: 30_000,
  })
}

/** What the favourites show of pages, whiteboards and projects comes from these lists. */
const SHOWN_FROM = new Set(['pages', 'whiteboards', 'workspaces'])

/**
 * Keeps the favourites as fresh as the rows they copy: when a page, a whiteboard or
 * a project changes here (renamed, trashed, restored, given another icon), the list
 * is asked again. Mount it once, in the shell.
 */
export function useFavouritesFreshness(workspaceId: string | undefined) {
  const queryClient = useQueryClient()
  useEffect(() => {
    if (!workspaceId) return
    const seen = new WeakMap<Query, unknown>()
    let timer: ReturnType<typeof setTimeout> | undefined
    const unsubscribe = queryClient.getQueryCache().subscribe((event) => {
      if (event.type !== 'updated' || event.action.type !== 'success') return
      const { query } = event
      if (!SHOWN_FROM.has(String(query.queryKey[0]))) return
      const before = seen.get(query)
      seen.set(query, query.state.data)
      // Only a change of something already shown: not a first load, not the same answer again.
      if (before === undefined || before === query.state.data) return
      clearTimeout(timer)
      timer = setTimeout(
        () => void queryClient.invalidateQueries({ queryKey: favouriteKeys.list(workspaceId) }),
        300,
      )
    })
    return () => {
      clearTimeout(timer)
      unsubscribe()
    }
  }, [queryClient, workspaceId])
}

function setList(
  queryClient: QueryClient,
  workspaceId: string,
  update: (current: Favourite[]) => Favourite[],
) {
  queryClient.setQueryData<Favourite[]>(favouriteKeys.list(workspaceId), (current) =>
    update(current ?? []),
  )
}

export interface FavouriteActions {
  list: Favourite[] | undefined
  /** The list could not be loaded and nothing is known of it. */
  failed: boolean
  retrying: boolean
  retry: () => void
  isFavourite: (ref: FavouriteRef) => boolean
  /** Adds at the end; the toast names it. */
  add: (ref: FavouriteRef, name: string) => void
  /** Removes it at once, with Undo. */
  remove: (ref: FavouriteRef, name: string) => void
  toggle: (ref: FavouriteRef, name: string) => void
  /** Saves a new order (all keys); shown at once, saved shortly after. */
  reorder: (keys: string[]) => void
}

/** The favourites and the ways to change them, for the sidebar, the top bar and the palette. */
export function useFavouriteActions(workspaceId: string | undefined): FavouriteActions {
  const { t } = useTranslation('sidebar')
  const queryClient = useQueryClient()
  const notify = useToast()
  const offerUndo = useSidebarUndo()
  const query = useFavourites(workspaceId)
  const list = query.data
  const orders = useRef(
    new Map<
      string,
      {
        confirmed: Favourite[]
        sequence: number
        tail: Promise<void>
        cancelPending?: () => void
        flush?: () => void
      }
    >(),
  )
  const scope = historyOwnerKey(queryClient, workspaceId)
  useEffect(() => {
    const lanes = orders.current
    return () => lanes.get(scope)?.flush?.()
  }, [scope, workspaceId])

  const failed = useCallback(
    (title: string, error: unknown) =>
      notify({ tone: 'error', title, description: errorMessage(error) }),
    [notify],
  )

  const post = useCallback(
    (ref: FavouriteRef) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/favourites', {
          params: { path: { workspace_id: workspaceId! } },
          // Only what the server takes: a favourite of the list carries more.
          body: { kind: ref.kind, target_id: ref.target_id },
        }),
      ),
    [workspaceId],
  )

  const saveOrder = useCallback(
    (keys: string[], expected: Favourite[]) =>
      unwrap(
        api.PUT('/api/v1/workspaces/{workspace_id}/favourites/order', {
          params: { path: { workspace_id: workspaceId! } },
          body: {
            items: keys.map(refOf),
            expected_items: expected.map((item) => ({
              ...refOf(favouriteKey(item)),
              favourite_id: item.favourite_id!,
            })),
          },
        }),
      ),
    [workspaceId],
  )

  const reorder = useCallback(
    (keys: string[]) => {
      if (!workspaceId) return
      const isCurrent = guardHistoryResponse(queryClient)
      const sameAccount = guardHistoryAccount(queryClient)
      const key = favouriteKeys.list(workspaceId)
      const current = queryClient.getQueryData<Favourite[]>(key) ?? []
      const lane = orders.current.get(scope) ?? {
        confirmed: current,
        sequence: 0,
        tail: Promise.resolve(),
        cancelPending: undefined,
        flush: undefined,
      }
      orders.current.set(scope, lane)
      const sequence = ++lane.sequence
      lane.cancelPending?.()
      void queryClient.cancelQueries({ queryKey: key })
      queryClient.setQueryData<Favourite[]>(key, inOrder(current, keys))

      const replay =
        (wanted: string[], expected: Favourite[]): ReplayAction =>
        async () => {
          if (orders.current.has(scope)) return false
          const isCurrent = guardHistoryResponse(queryClient)
          try {
            const saved = await saveOrder(wanted, expected)
            if (!sameAccount()) return false
            queryClient.setQueryData<Favourite[]>(key, saved.items)
            return isCurrent() ? replay(expected.map(favouriteKey), saved.items) : false
          } finally {
            if (sameAccount()) void queryClient.invalidateQueries({ queryKey: key })
          }
        }

      const persist = () => {
        lane.cancelPending = lane.flush = undefined
        lane.tail = lane.tail.then(async () => {
          if (sequence !== lane.sequence) return
          const before = lane.confirmed
          try {
            if (!sameAccount()) return
            const saved = await saveOrder(keys, before)
            if (!sameAccount()) return
            lane.confirmed = saved.items
            if (sequence === lane.sequence && isCurrent())
              offerUndo({ title: t('toast.moved') }, replay(before.map(favouriteKey), saved.items))
          } catch (error) {
            if (sameAccount() && sequence === lane.sequence) {
              if (isApiError(error, 409)) void queryClient.invalidateQueries({ queryKey: key })
              failed(t('favourites.moveFailed'), error)
            }
          } finally {
            if (sequence === lane.sequence) {
              if (sameAccount()) queryClient.setQueryData(key, lane.confirmed)
              orders.current.delete(scope)
            }
          }
        })
      }
      const timer = setTimeout(persist, SAVE_DELAY)
      lane.cancelPending = () => clearTimeout(timer)
      lane.flush = () => {
        clearTimeout(timer)
        persist()
      }
    },
    [workspaceId, queryClient, scope, saveOrder, failed, offerUndo, t],
  )

  const add = useCallback(
    (ref: FavouriteRef, name: string) => {
      if (!workspaceId) return
      const isCurrent = guardHistoryResponse(queryClient)
      post(ref).then(
        (item) => {
          if (!isCurrent()) return
          setList(queryClient, workspaceId, (current) => withAdded(current, item))
          notify({ title: t('favourites.added', { name }) })
        },
        (error: unknown) => {
          if (isCurrent()) failed(t('favourites.addFailed', { name }), error)
        },
      )
    },
    [workspaceId, post, queryClient, notify, failed, t],
  )

  const remove = useCallback(
    (ref: FavouriteRef, name: string) => {
      if (!workspaceId) return
      const key = favouriteKeys.list(workspaceId)
      const removeItem = async (expected?: string): Promise<ReplayAction | void> => {
        const isCurrent = guardHistoryResponse(queryClient)
        const request = api.DELETE(
          '/api/v1/workspaces/{workspace_id}/favourites/{kind}/{target_id}',
          {
            params: {
              path: { workspace_id: workspaceId, kind: ref.kind, target_id: ref.target_id },
              query: { remember: true, expected_favourite_id: expected },
            },
          },
        )
        await unwrap(request)
        const token = (await request).response.headers.get('X-Undo-Token')
        if (!isCurrent()) return
        void queryClient.cancelQueries({ queryKey: key })
        setList(queryClient, workspaceId, (current) => withRemoved(current, ref))
        if (!token) return
        return async () => {
          const isCurrent = guardHistoryResponse(queryClient)
          const saved = await unwrap(
            api.POST('/api/v1/workspaces/{workspace_id}/favourites/restore', {
              params: { path: { workspace_id: workspaceId } },
              body: { undo_token: token },
            }),
          )
          if (!isCurrent()) return false
          queryClient.setQueryData<Favourite[]>(key, saved.items)
          const restored = saved.items.find((item) => favouriteKey(item) === favouriteKey(ref))
          const identity = restored?.favourite_id
          if (identity) return () => removeItem(identity)
        }
      }
      const isCurrent = guardHistoryResponse(queryClient)
      void removeItem().then(
        (undo) => {
          if (!isCurrent()) return
          const message = { title: t('favourites.removed', { name }) }
          if (undo) offerUndo(message, undo)
          else notify(message)
        },
        (error: unknown) => {
          if (isCurrent()) failed(t('favourites.removeFailed', { name }), error)
        },
      )
    },
    [workspaceId, queryClient, notify, failed, offerUndo, t],
  )

  return useMemo(
    () => ({
      list,
      failed: !list && query.isError,
      retrying: query.isFetching,
      retry: () => void query.refetch(),
      isFavourite: (ref: FavouriteRef) => isFavourite(list, ref),
      add,
      remove,
      toggle: (ref: FavouriteRef, name: string) =>
        isFavourite(list, ref) ? remove(ref, name) : add(ref, name),
      reorder,
    }),
    [list, query, add, remove, reorder],
  )
}
