import { useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { useLayoutEffect } from 'react'
import { meQuery } from '@/api/hooks'
import type { Me } from '@/api/hooks'

const owners = new WeakMap<
  QueryClient,
  { account?: string; workspace?: string; accountVersion: number; version: number }
>()
const replays = new WeakMap<QueryClient, Map<string, string[]>>()

function owner(client: QueryClient) {
  const account = () => client.getQueryData<Me | null>(meQuery.queryKey)?.user.id
  let current = owners.get(client)
  if (!current) {
    const state = { account: account(), workspace: undefined, accountVersion: 0, version: 0 }
    client.getQueryCache().subscribe(({ query }) => {
      if (query.queryKey.length !== 1 || query.queryKey[0] !== meQuery.queryKey[0]) return
      const next = account()
      if (next !== state.account) {
        state.account = next
        state.accountVersion += 1
        state.version += 1
      }
    })
    owners.set(client, state)
    current = state
  }
  return current
}

export function useActiveHistoryWorkspace(workspace?: string) {
  const client = useQueryClient()
  useLayoutEffect(() => {
    const state = owner(client)
    state.workspace = workspace
    state.version += 1
    return () => {
      state.workspace = undefined
      state.version += 1
    }
  }, [client, workspace])
}

export function historyOwnerKey(client: QueryClient, workspace?: string) {
  const state = owner(client)
  return JSON.stringify([
    state.account ?? '',
    workspace ?? state.workspace ?? '',
    state.accountVersion,
  ])
}

/** Opaque references to the sequences confirmed by this stack's successful replays. */
export function undoReplayHeaders(client: QueryClient, scope: string) {
  const ids = replays.get(client)?.get(scope)
  return ids?.length ? { 'X-Undo-Replay': ids.join(',') } : undefined
}

export function rememberUndoReplay(
  client: QueryClient,
  scope: string,
  id: string | null | undefined,
) {
  if (!id) return
  let scopes = replays.get(client)
  if (!scopes) {
    scopes = new Map()
    replays.set(client, scopes)
  }
  const ids = scopes.get(scope) ?? []
  scopes.set(scope, [...ids.slice(-49), id])
}

/** A response is usable only if ownership stayed the same throughout the request. */
export function guardHistoryResponse(client: QueryClient) {
  const state = owner(client)
  const version = state.version
  return () => state.version === version
}

/** A scoped save may finish after navigation, while the account is still the same. */
export function guardHistoryAccount(client: QueryClient) {
  const state = owner(client)
  const version = state.accountVersion
  return () => state.accountVersion === version
}
