import { keepPreviousData, useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useMe, useReadsWorkspace } from '@/api/hooks'

export type Connector = Schemas['ConnectorOut']
export type ConnectorAction = Schemas['ConnectorActionSpec']
export type SecretField = Schemas['ConnectorSecretField']
export type Connection = Schemas['ConnectionOut']
export type ConnectionState = Schemas['ConnectionState']
// The kinds a person creates in a workspace; instance admins also create instance ones.
export type ConnectionScope = Schemas['ConnectionCreate']['scope'] | 'instance'
export type Overview = Schemas['ConnectionsOverviewOut']
export type SetupStep = Schemas['SetupStepOut']
export type Discovery = Schemas['DiscoveryOut']
export type Estimate = Schemas['EstimateOut']
export type Audience = Schemas['ConnectionAudienceOut']
export type Run = Schemas['ConnectionRunOut']
export type Delivery = Schemas['WebhookDeliveryOut']
export type UnrestrictedItem = Schemas['UnrestrictedItemOut']
export type ConnectionCreate = Schemas['ConnectionCreate']
export type ConnectionUpdate = Schemas['ConnectionUpdate']
export type RoutingRule = Schemas['RoutingRuleOut']
export type RouteConditions = Schemas['RouteConditions']
export type UnroutedItem = Schemas['UnroutedItemOut']
export type RuleSuggestion = Schemas['RuleSuggestionOut']
export type InboxRouting = Schemas['InboxRoutingOut']
export type InboxRoutingRule = Schemas['InboxRoutingRuleOut']
export type InboxRoutingCounts = Schemas['InboxRoutingCountsOut']
export type RoutedItem = Schemas['RoutedItemOut']
export type ReroutePlan = Schemas['ReroutePlanOut']
export type RerouteGroup = Schemas['RerouteGroupOut']

export const sourceKeys = {
  connectors: ['connectors'] as const,
  list: (workspaceId: string) => ['connections', 'list', workspaceId] as const,
  overview: (workspaceId: string) => ['connections', 'overview', workspaceId] as const,
  one: (connectionId: string) => ['connections', 'one', connectionId] as const,
  runs: (connectionId: string) => ['connections', 'one', connectionId, 'runs'] as const,
  deliveries: (connectionId: string) => ['connections', 'one', connectionId, 'deliveries'] as const,
  unrestricted: (connectionId: string) =>
    ['connections', 'one', connectionId, 'unrestricted'] as const,
  actions: (connectionId: string) => ['connections', 'one', connectionId, 'actions'] as const,
  audience: (connectionId: string, target?: AudienceTarget) =>
    ['connections', 'one', connectionId, 'audience', target ?? null] as const,
  // What the person reads of the rules and of what waits depends on their access: kept per
  // person.
  rules: (connectionId: string, userId: string) =>
    ['connections', 'one', connectionId, 'rules', userId] as const,
  preview: (connectionId: string, conditions: Partial<RouteConditions>, ruleId?: string) =>
    ['connections', 'one', connectionId, 'rules', 'preview', conditions, ruleId ?? null] as const,
  suggestions: (connectionId: string, userId: string) =>
    ['connections', 'one', connectionId, 'rules', 'suggestions', userId] as const,
  ruleAudience: (connectionId: string, ruleId: string) =>
    ['connections', 'one', connectionId, 'rules', 'audience', ruleId] as const,
  // Under the rules: a change of them, or of what waits, refreshes it.
  routed: (connectionId: string) =>
    ['connections', 'one', connectionId, 'rules', 'routed'] as const,
  reroute: (connectionId: string) =>
    ['connections', 'one', connectionId, 'rules', 'reroute'] as const,
  unrouted: (connectionId: string, userId: string) =>
    ['connections', 'one', connectionId, 'unrouted', userId] as const,
  unroutedItem: (unroutedId: string, userId: string) =>
    ['connections', 'unrouted', 'item', unroutedId, userId] as const,
  workspaceRules: (workspaceId: string, userId: string) =>
    ['connections', 'rules', workspaceId, userId] as const,
  workspaceUnrouted: (workspaceId: string, userId: string) =>
    ['connections', 'unrouted', workspaceId, userId] as const,
  // What waits for the person's decision, theirs alone: any change of the rules or of what
  // waits refreshes it.
  inbox: (userId: string, workspaceId?: string) =>
    ['connections', 'inbox', userId, 'rules', 'unrouted', workspaceId ?? null] as const,
  inboxCounts: (userId: string) =>
    ['connections', 'inbox', userId, 'counts', 'rules', 'unrouted'] as const,
  instance: ['connections', 'instance'] as const,
}

/**
 * The queries of rules and of what waits (lists, counts, suggestions): what they show
 * depends on the person's access, so a change of it refreshes them.
 */
export function isRoutingQuery({ queryKey }: { queryKey: readonly unknown[] }): boolean {
  return (
    queryKey[0] === 'connections' && (queryKey.includes('rules') || queryKey.includes('unrouted'))
  )
}

export interface AudienceTarget {
  project_id?: string
  level_rank?: number
  private?: boolean
}

export function hasCapability(
  subject: { capabilities: string[] } | undefined,
  capability: 'pull' | 'webhook' | 'actions' | 'discovery',
): boolean {
  return subject?.capabilities.includes(capability) ?? false
}

/** The connectors installed on this instance, by name. */
export function useConnectors() {
  return useQuery({
    queryKey: sourceKeys.connectors,
    queryFn: async () => {
      const connectors = await unwrap(api.GET('/api/v1/connectors'))
      return [...connectors].sort((a, b) => a.name.localeCompare(b.name))
    },
    staleTime: 5 * 60_000,
  })
}

export function useConnector(key: string | undefined): Connector | undefined {
  return useConnectors().data?.find((connector) => connector.key === key)
}

/**
 * How often to look again while something moves: quickly at first, then less
 * and less, so a long import does not hammer the server. Nothing moving: once a
 * minute, so the times stay right.
 */
export function pollDelay(busyPolls: number): number {
  return Math.min(2000 * 1.5 ** busyPolls, 15_000)
}

const IDLE_POLL = 60_000

/** True while the connection imports or waits for its first import. */
export function isBusy(connection: Connection): boolean {
  return (
    connection.health.running ||
    (connection.state === 'active' &&
      hasCapability(connection, 'pull') &&
      connection.health.last_success_at === null &&
      connection.health.consecutive_failures === 0)
  )
}

/** Polls with backoff while `busy` says something is moving. */
function useBackoff<T>(busy: (data: T | undefined) => boolean) {
  const polls = useRef(0)
  return (data: T | undefined) => {
    if (!busy(data)) {
      polls.current = 0
      return IDLE_POLL
    }
    polls.current += 1
    return pollDelay(polls.current - 1)
  }
}

/** The connections the caller can see in a workspace, read once. */
export function fetchConnections(workspaceId: string) {
  return unwrap(
    api.GET('/api/v1/workspaces/{workspace_id}/connections', {
      params: { path: { workspace_id: workspaceId } },
    }),
  )
}

/** Every connection of the whole instance, whatever its workspace. Instance admins only. */
export function useInstanceConnections(enabled: boolean) {
  return useQuery({
    queryKey: sourceKeys.instance,
    queryFn: () => unwrap(api.GET('/api/v1/instance/connections')),
    enabled,
    staleTime: 30_000,
  })
}

/** The connections the caller can see in a workspace: shared ones and their own. */
export function useConnections(workspaceId: string | undefined) {
  const interval = useBackoff<Connection[]>((data) => data?.some(isBusy) ?? false)
  return useQuery({
    queryKey: sourceKeys.list(workspaceId ?? ''),
    queryFn: () => fetchConnections(workspaceId!),
    enabled: useReadsWorkspace(workspaceId),
    staleTime: 30_000,
    refetchInterval: (query) => interval(query.state.data),
  })
}

/** Counts by state and the shared connections that need attention. Admins only. */
export function useOverview(workspaceId: string, enabled: boolean) {
  return useQuery({
    queryKey: sourceKeys.overview(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/connections/overview', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    enabled,
    refetchInterval: IDLE_POLL,
  })
}

export function fetchConnection(connectionId: string) {
  return unwrap(
    api.GET('/api/v1/connections/{connection_id}', {
      params: { path: { connection_id: connectionId } },
    }),
  )
}

export function useConnection(connectionId: string | undefined) {
  const interval = useBackoff<Connection>((data) => (data ? isBusy(data) : false))
  return useQuery({
    queryKey: sourceKeys.one(connectionId ?? ''),
    queryFn: () => fetchConnection(connectionId!),
    enabled: Boolean(connectionId),
    refetchInterval: (query) => interval(query.state.data),
  })
}

/** Puts a connection the API returned in every cache that shows it. */
export function storeConnection(queryClient: QueryClient, connection: Connection) {
  queryClient.setQueryData(sourceKeys.one(connection.id), connection)
  queryClient.setQueryData<Connection[]>(sourceKeys.list(connection.workspace_id), (list) => {
    if (!list) return list
    const index = list.findIndex((item) => item.id === connection.id)
    if (index === -1) return [...list, connection]
    return list.map((item) => (item.id === connection.id ? connection : item))
  })
  if (connection.scope === 'instance') {
    // The list of the whole instance shows it too; read again when next shown.
    queryClient.setQueryData<Connection[]>(sourceKeys.instance, (list) => {
      if (!list) return list
      const index = list.findIndex((item) => item.id === connection.id)
      if (index === -1) return [...list, connection]
      return list.map((item) => (item.id === connection.id ? connection : item))
    })
    void queryClient.invalidateQueries({ queryKey: sourceKeys.instance, refetchType: 'none' })
  }
}

export function forgetConnection(queryClient: QueryClient, connection: Connection) {
  queryClient.setQueryData<Connection[]>(sourceKeys.list(connection.workspace_id), (list) =>
    list?.filter((item) => item.id !== connection.id),
  )
  queryClient.removeQueries({ queryKey: sourceKeys.one(connection.id) })
  if (connection.scope === 'instance') {
    queryClient.setQueryData<Connection[]>(sourceKeys.instance, (list) =>
      list?.filter((item) => item.id !== connection.id),
    )
    void queryClient.invalidateQueries({ queryKey: sourceKeys.instance })
  }
}

export function useInvalidateConnections() {
  const queryClient = useQueryClient()
  return (workspaceId: string) =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: sourceKeys.list(workspaceId) }),
      queryClient.invalidateQueries({ queryKey: sourceKeys.overview(workspaceId) }),
      queryClient.invalidateQueries({ queryKey: sourceKeys.instance }),
    ])
}

const RUNS_PAGE = 20

/** Sync runs, most recent first, a page at a time. */
export function useRuns(connectionId: string, busy: boolean) {
  return useInfiniteQuery({
    queryKey: sourceKeys.runs(connectionId),
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/connections/{connection_id}/runs', {
          params: {
            path: { connection_id: connectionId },
            query: { cursor: pageParam, limit: RUNS_PAGE },
          },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    refetchInterval: busy ? 5000 : false,
  })
}

export function useDeliveries(connectionId: string, interval: number | false = false) {
  return useQuery({
    queryKey: sourceKeys.deliveries(connectionId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/connections/{connection_id}/deliveries', {
          params: { path: { connection_id: connectionId } },
        }),
      ),
    refetchInterval: interval,
  })
}

export function useUnrestricted(connectionId: string, enabled = true) {
  return useQuery({
    queryKey: sourceKeys.unrestricted(connectionId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/connections/{connection_id}/unrestricted', {
          params: { path: { connection_id: connectionId } },
        }),
      ),
    enabled,
  })
}

export function useAudience(
  connectionId: string | undefined,
  target?: AudienceTarget,
  enabled = true,
) {
  return useQuery({
    queryKey: sourceKeys.audience(connectionId ?? '', target),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/connections/{connection_id}/audience', {
          params: { path: { connection_id: connectionId! }, query: target },
        }),
      ),
    enabled: Boolean(connectionId) && enabled,
  })
}

// --- Calls ------------------------------------------------------------------

type ConnectionVerb = 'pause' | 'resume' | 'retry' | 'activate'

export function connectionCall(connectionId: string, verb: ConnectionVerb) {
  const path = { connection_id: connectionId }
  switch (verb) {
    case 'pause':
      return unwrap(api.POST('/api/v1/connections/{connection_id}/pause', { params: { path } }))
    case 'resume':
      return unwrap(api.POST('/api/v1/connections/{connection_id}/resume', { params: { path } }))
    case 'retry':
      return unwrap(api.POST('/api/v1/connections/{connection_id}/retry', { params: { path } }))
    case 'activate':
      return unwrap(api.POST('/api/v1/connections/{connection_id}/activate', { params: { path } }))
  }
}

export function syncConnection(connectionId: string, full: boolean) {
  return unwrap(
    api.POST('/api/v1/connections/{connection_id}/sync', {
      params: { path: { connection_id: connectionId } },
      body: { full },
    }),
  )
}

export function createConnection(workspaceId: string, body: ConnectionCreate) {
  return unwrap(
    api.POST('/api/v1/workspaces/{workspace_id}/connections', {
      params: { path: { workspace_id: workspaceId } },
      body,
    }),
  )
}

/** For instance admins: a source for the whole instance, with this workspace as fallback. */
export function createInstanceConnection(body: Schemas['InstanceConnectionCreate']) {
  return unwrap(api.POST('/api/v1/instance/connections', { body }))
}

export function updateConnection(connectionId: string, body: ConnectionUpdate) {
  return unwrap(
    api.PATCH('/api/v1/connections/{connection_id}', {
      params: { path: { connection_id: connectionId } },
      body,
    }),
  )
}

export function deleteConnection(connectionId: string, items: 'keep' | 'purge') {
  return unwrap(
    api.DELETE('/api/v1/connections/{connection_id}', {
      params: { path: { connection_id: connectionId }, query: { items } },
    }),
  )
}

export function checkConnection(connectionId: string) {
  return unwrap(
    api.POST('/api/v1/connections/{connection_id}/check', {
      params: { path: { connection_id: connectionId } },
    }),
  )
}

export function discoverConnection(connectionId: string) {
  return unwrap(
    api.POST('/api/v1/connections/{connection_id}/discover', {
      params: { path: { connection_id: connectionId } },
    }),
  )
}

export function estimateConnection(connectionId: string) {
  return unwrap(
    api.POST('/api/v1/connections/{connection_id}/estimate', {
      params: { path: { connection_id: connectionId } },
    }),
  )
}

export function decideUnrestricted(
  connectionId: string,
  itemId: string,
  decision: 'accept' | 'keep',
) {
  const path = { connection_id: connectionId, item_id: itemId }
  return decision === 'accept'
    ? unwrap(
        api.POST('/api/v1/connections/{connection_id}/unrestricted/{item_id}/accept', {
          params: { path },
        }),
      )
    : unwrap(
        api.POST('/api/v1/connections/{connection_id}/unrestricted/{item_id}/keep', {
          params: { path },
        }),
      )
}

export function useConnectionActions(connectionId: string, enabled: boolean) {
  return useQuery({
    queryKey: sourceKeys.actions(connectionId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/connections/{connection_id}/actions', {
          params: { path: { connection_id: connectionId } },
        }),
      ),
    enabled,
  })
}

export function runAction(connectionId: string, action: string, input: Record<string, unknown>) {
  return unwrap(
    api.POST('/api/v1/connections/{connection_id}/actions/{action}', {
      params: { path: { connection_id: connectionId, action } },
      body: { input },
    }),
  )
}

/** For an instance admin who administers its workspace: a shared source for the whole instance. */
export function makeInstanceConnection(connectionId: string) {
  return unwrap(
    api.POST('/api/v1/connections/{connection_id}/make-instance', {
      params: { path: { connection_id: connectionId } },
    }),
  )
}

// --- Routing ------------------------------------------------------------------

/** Where the latest items the person reads went when they arrived, and what sent them. */
export function useRoutedItems(connectionId: string) {
  return useQuery({
    queryKey: sourceKeys.routed(connectionId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/connections/{connection_id}/routed-items', {
          params: { path: { connection_id: connectionId } },
        }),
      ),
  })
}

/**
 * What the rules as they are now would file in another project of the same workspace, among
 * the imports the person reads and may move. Each group moves with the move of imports.
 */
export function useReroutePlan(connectionId: string, enabled: boolean) {
  return useQuery({
    queryKey: sourceKeys.reroute(connectionId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/connections/{connection_id}/reroute', {
          params: { path: { connection_id: connectionId } },
        }),
      ),
    enabled,
    retry: false,
  })
}

export function useRoutingRules(connectionId: string, enabled = true) {
  const userId = useMe().data?.user.id ?? ''
  return useQuery({
    queryKey: sourceKeys.rules(connectionId, userId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/connections/{connection_id}/routing-rules', {
          params: { path: { connection_id: connectionId } },
        }),
      ),
    enabled: enabled && Boolean(userId),
  })
}

/**
 * How conditions fare on the latest items of the connection the person reads and on what
 * waits there: what the rules above take first is counted apart. For a new rule every rule
 * is above; for the rule ``ruleId``, those above it.
 */
export function useRoutingPreview(
  connectionId: string,
  conditions: Partial<RouteConditions>,
  enabled: boolean,
  ruleId?: string,
) {
  return useQuery({
    queryKey: sourceKeys.preview(connectionId, conditions, ruleId),
    queryFn: () =>
      unwrap(
        api.POST('/api/v1/connections/{connection_id}/routing-rules/preview', {
          params: { path: { connection_id: connectionId } },
          body: { conditions: conditions as RouteConditions, rule_id: ruleId ?? null },
        }),
      ),
    enabled,
    staleTime: 30_000,
    // Keeps the last answer on screen while the conditions are typed.
    placeholderData: keepPreviousData,
  })
}

/** Who reads what a rule files; refused to someone who cannot open its project. */
export function useRuleAudience(connectionId: string, ruleId: string, enabled: boolean) {
  return useQuery({
    queryKey: sourceKeys.ruleAudience(connectionId, ruleId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/connections/{connection_id}/routing-rules/{rule_id}/audience', {
          params: { path: { connection_id: connectionId, rule_id: ruleId } },
        }),
      ),
    enabled,
    retry: false,
  })
}

export function updateRoutingRule(
  connectionId: string,
  ruleId: string,
  body: Schemas['RoutingRuleUpdate'],
): Promise<RoutingRule> {
  return unwrap(
    api.PATCH('/api/v1/connections/{connection_id}/routing-rules/{rule_id}', {
      params: { path: { connection_id: connectionId, rule_id: ruleId } },
      body,
    }),
  )
}

export function createRoutingRule(
  connectionId: string,
  body: Schemas['RoutingRuleCreate'],
): Promise<RoutingRule> {
  return unwrap(
    api.POST('/api/v1/connections/{connection_id}/routing-rules', {
      params: { path: { connection_id: connectionId } },
      body,
    }),
  )
}

export function reorderRoutingRules(connectionId: string, ruleIds: string[]) {
  return unwrap(
    api.PUT('/api/v1/connections/{connection_id}/routing-rules/order', {
      params: { path: { connection_id: connectionId } },
      body: { rule_ids: ruleIds },
    }),
  )
}

/** Accept a rule as it was seen, in the revision shown (409 once it changed). */
export function acceptRoutingRule(connectionId: string, ruleId: string, seen: string) {
  return unwrap(
    api.POST('/api/v1/connections/{connection_id}/routing-rules/{rule_id}/accept', {
      params: {
        path: { connection_id: connectionId, rule_id: ruleId },
        query: { expected_updated_at: seen },
      },
    }),
  )
}

/**
 * Remove a rule, only as it was in the revision seen (409 once it changed); a refusal also
 * holds only while the rule waits to be accepted.
 */
export function deleteRoutingRule(
  connectionId: string,
  ruleId: string,
  seen: { revision: string; refusing?: boolean },
) {
  return unwrap(
    api.DELETE('/api/v1/connections/{connection_id}/routing-rules/{rule_id}', {
      params: {
        path: { connection_id: connectionId, rule_id: ruleId },
        query: { expected_updated_at: seen.revision, ...(seen.refusing ? { pending: true } : {}) },
      },
    }),
  )
}

/** For owners and admins: the rules of any source that file into the workspace. */
export function useWorkspaceRoutingRules(workspaceId: string, enabled: boolean) {
  const userId = useMe().data?.user.id ?? ''
  return useQuery({
    queryKey: sourceKeys.workspaceRules(workspaceId, userId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/routing-rules', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    enabled: enabled && Boolean(userId),
  })
}

export function useUnrouted(connectionId: string, enabled = true) {
  const userId = useMe().data?.user.id ?? ''
  return useQuery({
    queryKey: sourceKeys.unrouted(connectionId, userId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/connections/{connection_id}/unrouted-items', {
          params: { path: { connection_id: connectionId } },
        }),
      ),
    enabled: enabled && Boolean(userId),
  })
}

/**
 * An item that waits, however old, for who could file it: null once it is gone or theirs
 * no longer (404), so what was cached of it is dropped.
 */
export function useUnroutedItem(unroutedId: string | null, enabled = true) {
  const userId = useMe().data?.user.id ?? ''
  return useQuery({
    queryKey: sourceKeys.unroutedItem(unroutedId ?? '', userId),
    queryFn: async () => {
      try {
        return await unwrap(
          api.GET('/api/v1/unrouted-items/{unrouted_id}', {
            params: { path: { unrouted_id: unroutedId! } },
          }),
        )
      } catch (error) {
        if (isApiError(error, 404) || isApiError(error, 403)) return null
        throw error
      }
    },
    enabled: enabled && Boolean(unroutedId) && Boolean(userId),
    retry: false,
  })
}

/**
 * The item that waits a new rule starts from: among those listed, else read alone once the
 * list is in, as it may be older than the newest listed; only an item of this connection.
 */
export function useWaitingItem(
  connectionId: string,
  unroutedId: string | null,
  listed: UnroutedItem[] | undefined,
): UnroutedItem | undefined {
  const found = unroutedId ? listed?.find((item) => item.id === unroutedId) : undefined
  const read = useUnroutedItem(unroutedId, listed !== undefined && !found)
  // Never what was cached of it before a read that failed: it may no longer be theirs.
  const alone = read.isError ? undefined : read.data
  return found ?? (alone?.connection_id === connectionId ? alone : undefined)
}

export function useWorkspaceUnrouted(workspaceId: string, enabled: boolean) {
  const userId = useMe().data?.user.id ?? ''
  return useQuery({
    queryKey: sourceKeys.workspaceUnrouted(workspaceId, userId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/unrouted-items', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    enabled: enabled && Boolean(userId),
  })
}

/**
 * File an item that waits. A level that is only a floor (one suggested) rises to the
 * project's level as it is when the item is filed.
 */
export function fileUnrouted(
  unroutedId: string,
  projectId: string,
  levelRank?: number,
  atLeast = false,
) {
  return unwrap(
    api.POST('/api/v1/unrouted-items/{unrouted_id}/file', {
      params: { path: { unrouted_id: unroutedId } },
      body: {
        project_id: projectId,
        level_rank: levelRank ?? null,
        ...(atLeast ? { at_least_project_level: true } : {}),
      },
    }),
  )
}

/** Rules worth adding, from what waits and where similar items already are. */
export function useRuleSuggestions(connectionId: string, enabled = true) {
  const userId = useMe().data?.user.id ?? ''
  return useQuery({
    queryKey: sourceKeys.suggestions(connectionId, userId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/connections/{connection_id}/routing-rules/suggestions', {
          params: { path: { connection_id: connectionId } },
        }),
      ),
    enabled: enabled && Boolean(userId),
    staleTime: 60_000,
  })
}

const sourceOf = (row: { workspace_id: string; connection_id: string }) =>
  `${row.workspace_id}:${row.connection_id}`

function countsBy<T extends { count: number }>(rows: T[], keyOf: (row: T) => string) {
  return new Map(rows.map((row) => [keyOf(row), row.count]))
}

/**
 * The sources (or workspaces) whose listed rows may all still be shown: counted now as
 * much as when the list was read, and as it lists. One counted less may have lost any of
 * them, which cannot be told: all of its rows wait for the list to be read again.
 */
function stillCounted(
  listed: string[],
  now: Map<string, number>,
  then: Map<string, number> | undefined,
): Set<string> {
  const shown = new Map<string, number>()
  for (const key of listed) shown.set(key, (shown.get(key) ?? 0) + 1)
  const kept = new Set<string>()
  for (const [key, count] of shown) {
    if ((now.get(key) ?? 0) >= Math.max(count, then?.get(key) ?? 0)) kept.add(key)
  }
  return kept
}

/** How often what waits for a decision is read again while it is shown. */
export const ROUTING_POLL = 60_000

/**
 * Items to sort and rules to accept in the workspaces the person administers, or in the
 * one given, newest first, a page at a time.
 *
 * Read again while shown, as the counts are, and at once when the counts change. Counts
 * read after the list drop at once what they may no longer count (a source, item or rule
 * made private since, a rule decided elsewhere) instead of showing it until the list is in.
 */
export function useInboxRouting(enabled: boolean, workspaceId?: string) {
  const userId = useMe().data?.user.id ?? ''
  const query = useInfiniteQuery({
    queryKey: sourceKeys.inbox(userId, workspaceId),
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/me/inbox/routing', {
          params: { query: { workspace_id: workspaceId, cursor: pageParam } },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled: enabled && Boolean(userId),
    staleTime: 15_000,
    refetchInterval: ROUTING_POLL,
    refetchOnWindowFocus: true,
  })
  const counts = useRoutingCounts(enabled)
  const { refetch } = query
  const lastCounts = useRef(counts.data)
  useEffect(() => {
    // Kept as they were by the cache when nothing changed: a new object is a change.
    if (enabled && lastCounts.current && counts.data !== lastCounts.current) void refetch()
    lastCounts.current = counts.data
  }, [enabled, counts.data, refetch])
  // The counts as they were when the list was read.
  const [read, setRead] = useState({ at: query.dataUpdatedAt, counts: counts.data })
  if (read.at !== query.dataUpdatedAt) setRead({ at: query.dataUpdatedAt, counts: counts.data })
  const pages = query.data?.pages
  const newer = counts.isSuccess && counts.dataUpdatedAt > query.dataUpdatedAt
  const countsData = newer ? counts.data : undefined
  const before = read.counts
  const data = useMemo(() => {
    if (!pages) return undefined
    const items = pages.flatMap((page) => page.items)
    const rules = pages.flatMap((page) => page.rules)
    if (!countsData) return { items, rules }
    const sources = stillCounted(
      items.map(sourceOf),
      countsBy(countsData.items, sourceOf),
      before && countsBy(before.items, sourceOf),
    )
    const workspaces = stillCounted(
      rules.map((rule) => rule.rule.workspace_id),
      countsBy(countsData.rules, (row) => row.workspace_id),
      before && countsBy(before.rules, (row) => row.workspace_id),
    )
    return {
      items: items.filter((item) => sources.has(sourceOf(item))),
      rules: rules.filter((rule) => workspaces.has(rule.rule.workspace_id)),
    }
  }, [pages, countsData, before])
  return {
    data,
    isPending: query.isPending,
    isError: query.isError,
    isSuccess: query.isSuccess,
    refetch: query.refetch,
    hasNextPage: query.hasNextPage,
    fetchNextPage: query.fetchNextPage,
    isFetchingNextPage: query.isFetchingNextPage,
  }
}

/**
 * How many items to sort and rules to accept wait, in full, by workspace (and source for
 * the items), without what they hold: for the counts of the shell, the Inbox and sources.
 */
export function useRoutingCounts(enabled: boolean, refetchInterval: number | false = false) {
  const userId = useMe().data?.user.id ?? ''
  return useQuery({
    queryKey: sourceKeys.inboxCounts(userId),
    queryFn: () => unwrap(api.GET('/api/v1/me/inbox/routing/counts')),
    enabled: enabled && Boolean(userId),
    staleTime: 15_000,
    refetchInterval,
    refetchOnWindowFocus: true,
  })
}
