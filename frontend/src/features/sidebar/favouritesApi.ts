import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { Query, QueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useToast } from '@/lib/toast'
import { favouriteKey, inOrder, isFavourite, refOf, withAdded, withRemoved } from './favourites'
import type { Favourite, FavouriteRef } from './favourites'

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
  const query = useFavourites(workspaceId)
  const list = query.data
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const before = useRef<Favourite[] | null>(null)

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
    (keys: string[]) =>
      unwrap(
        api.PUT('/api/v1/workspaces/{workspace_id}/favourites/order', {
          params: { path: { workspace_id: workspaceId! } },
          body: { items: keys.map(refOf) },
        }),
      ),
    [workspaceId],
  )

  const reorder = useCallback(
    (keys: string[]) => {
      if (!workspaceId) return
      const key = favouriteKeys.list(workspaceId)
      const current = queryClient.getQueryData<Favourite[]>(key) ?? []
      before.current ??= current
      void queryClient.cancelQueries({ queryKey: key })
      queryClient.setQueryData<Favourite[]>(key, inOrder(current, keys))
      if (timer.current) clearTimeout(timer.current)
      timer.current = setTimeout(() => {
        timer.current = null
        const restore = before.current ?? current
        before.current = null
        // A refetch can replace the optimistic cache before the debounce ends.
        saveOrder(keys).then(
          (saved) => {
            // Newer moves are waiting: they win over this answer.
            if (!timer.current) queryClient.setQueryData<Favourite[]>(key, saved.items)
          },
          (error: unknown) => {
            queryClient.setQueryData<Favourite[]>(key, restore)
            failed(t('favourites.moveFailed'), error)
          },
        )
      }, SAVE_DELAY)
    },
    [workspaceId, queryClient, saveOrder, failed, t],
  )

  const add = useCallback(
    (ref: FavouriteRef, name: string) => {
      if (!workspaceId) return
      post(ref).then(
        (item) => {
          setList(queryClient, workspaceId, (current) => withAdded(current, item))
          notify({ title: t('favourites.added', { name }) })
        },
        (error: unknown) => failed(t('favourites.addFailed', { name }), error),
      )
    },
    [workspaceId, post, queryClient, notify, failed, t],
  )

  const remove = useCallback(
    (ref: FavouriteRef, name: string) => {
      if (!workspaceId) return
      const key = favouriteKeys.list(workspaceId)
      const previous = queryClient.getQueryData<Favourite[]>(key) ?? []
      const undo = () =>
        post(ref).then(
          (item) => {
            // Back at its place, not at the end.
            const order = previous.map(favouriteKey)
            setList(queryClient, workspaceId, (current) => inOrder(withAdded(current, item), order))
            void saveOrder(order)
          },
          (error: unknown) => failed(t('favourites.addFailed', { name }), error),
        )
      unwrap(
        api.DELETE('/api/v1/workspaces/{workspace_id}/favourites/{kind}/{target_id}', {
          // Not a spread of the favourite: its own workspace_id (null for one of this
          // workspace) would take the place of the workspace in the path.
          params: {
            path: { workspace_id: workspaceId, kind: ref.kind, target_id: ref.target_id },
          },
        }),
      ).then(
        () => {
          // The sidebar reloads its projection after a cache write. Wait for the delete to commit.
          void queryClient.cancelQueries({ queryKey: key })
          setList(queryClient, workspaceId, (current) => withRemoved(current, ref))
          notify({
            title: t('favourites.removed', { name }),
            action: { label: t('toast.undo'), onClick: () => void undo() },
          })
        },
        (error: unknown) => failed(t('favourites.removeFailed', { name }), error),
      )
    },
    [workspaceId, queryClient, post, saveOrder, notify, failed, t],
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
