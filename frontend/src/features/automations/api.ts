import {
  useInfiniteQuery,
  useMutation,
  useMutationState,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { api, ApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import type { Workspace } from '@/api/hooks'

export type Rule = Schemas['AutomationRuleOut']
export type Run = Schemas['AutomationRunOut']
export type DryRun = Schemas['AutomationDryRun']
export type Overview = Schemas['AutomationOverview']
export type OverviewRule = Schemas['AutomationOverviewRule']
export type LivingBlock = Schemas['AutomationLivingBlockOut']
/** How a living block lays out its answer; `auto` leaves the choice to each refresh. */
export type BlockShape = NonNullable<LivingBlock['shape']>
export type Trigger = Rule['trigger']
export type Conditions = Rule['conditions']
export type Action = Rule['action']
export type ActionType = Action['type']
export type TriggerType = Trigger['type']
export type RuleState = Rule['state']

export type RuleCreate = Schemas['AutomationRuleCreate']
export type RuleUpdate = Schemas['AutomationRuleUpdate']
export type LivingBlockCreate = Schemas['AutomationLivingBlockCreate']

export const automationKeys = {
  all: ['automations'] as const,
  /** Every list of rules of a workspace; with a project, the rules that act in it. */
  rules: (workspaceId: string, projectId?: string) =>
    projectId
      ? (['automations', 'rules', workspaceId, projectId] as const)
      : (['automations', 'rules', workspaceId] as const),
  overview: (workspaceId: string, projectId?: string) =>
    ['automations', 'overview', workspaceId, projectId ?? 'all'] as const,
  rule: (ruleId: string) => ['automations', 'rule', ruleId] as const,
  runs: (ruleId: string, limit: number) => ['automations', 'rule', ruleId, 'runs', limit] as const,
  blocks: (pageId: string) => ['automations', 'blocks', pageId] as const,
}

/** Actions that act on one memory item at a time; the others write a page region. */
export const ITEM_ACTIONS: readonly ActionType[] = [
  'summarise',
  'extract_facts',
  'classify',
  'notify',
  'connection_action',
  'webhook',
]
/** Actions that need a model to run. */
export const MODEL_ACTIONS: readonly ActionType[] = [
  'summarise',
  'extract_facts',
  'classify',
  'living_block',
]
/** Actions that only make sense in reaction to an event. */
export const EVENT_ONLY_ACTIONS: readonly ActionType[] = ['notify', 'connection_action', 'webhook']
/** Actions that send what a rule matches out of Syna: admins write them. */
export const ADMIN_ACTIONS: readonly ActionType[] = ['webhook']

export function isItemAction(type: ActionType): boolean {
  return ITEM_ACTIONS.includes(type)
}

/** The rules the person can see; with a project, those that act in it. */
export function useRules(workspaceId: string, projectId?: string) {
  return useQuery({
    queryKey: automationKeys.rules(workspaceId, projectId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/automation-rules', {
          params: { path: { workspace_id: workspaceId }, query: { project_id: projectId } },
        }),
      ),
  })
}

export function useOverview(workspaceId: string, enabled = true, projectId?: string) {
  return useQuery({
    queryKey: automationKeys.overview(workspaceId, projectId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/automation-overview', {
          params: { path: { workspace_id: workspaceId }, query: { project_id: projectId } },
        }),
      ),
    enabled,
    refetchInterval: 60_000,
  })
}

export function useRule(ruleId: string | undefined) {
  return useQuery({
    queryKey: automationKeys.rule(ruleId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/automation-rules/{rule_id}', {
          params: { path: { rule_id: ruleId! } },
        }),
      ),
    enabled: Boolean(ruleId),
    // While it works on what was asked, the count goes down by itself.
    refetchInterval: (query) => (query.state.data?.waiting?.asked ? 30_000 : false),
  })
}

/** The runs of a rule, newest first, a page at a time. */
export type RunOutcome = 'done' | 'skipped' | 'failed'

export function useRuns(
  ruleId: string,
  pageSize: number,
  enabled = true,
  outcome: RunOutcome | null = null,
) {
  return useInfiniteQuery({
    queryKey: [...automationKeys.runs(ruleId, pageSize), outcome ?? 'all'] as const,
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/automation-rules/{rule_id}/runs', {
          params: {
            path: { rule_id: ruleId },
            query: {
              limit: pageSize,
              ...(outcome ? { outcome } : {}),
              ...(pageParam ? { cursor: pageParam } : {}),
            },
          },
        }),
      ),
    getNextPageParam: (last) => last.next_cursor,
    enabled,
    // A queued run shows up within seconds; nothing moving: once in a while.
    refetchInterval: (query) =>
      query.state.data?.pages.some((page) => page.items.some((run) => run.status === 'running'))
        ? 2_000
        : 15_000,
  })
}

/** The time zone scheduled rules run in: the workspace's, which every member can read. */
export function useTimeZone(workspace: Workspace): string {
  return workspace.time_zone
}

export function useInvalidateRules() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: automationKeys.all })
}

/** Writes a changed rule into the caches at once, so switches and states respond immediately. */
export function usePutRule() {
  const queryClient = useQueryClient()
  return (rule: Rule) => {
    queryClient.setQueryData(automationKeys.rule(rule.id), rule)
    queryClient.setQueriesData<Rule[]>(
      { queryKey: automationKeys.rules(rule.workspace_id) },
      (rules) => rules?.map((item) => (item.id === rule.id ? rule : item)),
    )
  }
}

export function useCreateRule(workspaceId: string) {
  const invalidate = useInvalidateRules()
  return useMutation({
    mutationFn: (body: RuleCreate) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/automation-rules', {
          params: { path: { workspace_id: workspaceId } },
          body: body as unknown as Schemas['AutomationRuleCreate'],
        }),
      ),
    onSettled: () => invalidate(),
  })
}

export function useUpdateRule() {
  const invalidate = useInvalidateRules()
  const put = usePutRule()
  return useMutation({
    mutationFn: ({ ruleId, ...body }: RuleUpdate & { ruleId: string }) =>
      unwrap(
        api.PATCH('/api/v1/automation-rules/{rule_id}', {
          params: { path: { rule_id: ruleId } },
          body: body as unknown as Schemas['AutomationRuleUpdate'],
        }),
      ),
    onSuccess: put,
    onSettled: () => invalidate(),
  })
}

export function useDeleteRule() {
  const invalidate = useInvalidateRules()
  return useMutation({
    mutationFn: (ruleId: string) =>
      unwrap(
        api.DELETE('/api/v1/automation-rules/{rule_id}', {
          params: { path: { rule_id: ruleId } },
        }),
      ),
    onSettled: () => invalidate(),
  })
}

type RuleCommand = 'restore-default' | 'take-ownership' | 'resume' | 'remove-agent-limits'

/** Restore a default, take a rule over, resume a paused one or remove the limits an agent's
 * token put on it: each answers the rule. */
export function useRuleCommand(command: RuleCommand) {
  const invalidate = useInvalidateRules()
  const put = usePutRule()
  return useMutation({
    mutationFn: (ruleId: string) => {
      const options = { params: { path: { rule_id: ruleId } } }
      if (command === 'restore-default') {
        return unwrap(api.POST('/api/v1/automation-rules/{rule_id}/restore-default', options))
      }
      if (command === 'take-ownership') {
        return unwrap(api.POST('/api/v1/automation-rules/{rule_id}/take-ownership', options))
      }
      if (command === 'remove-agent-limits') {
        return unwrap(api.POST('/api/v1/automation-rules/{rule_id}/remove-agent-limits', options))
      }
      return unwrap(api.POST('/api/v1/automation-rules/{rule_id}/resume', options))
    },
    onSuccess: put,
    onSettled: () => invalidate(),
  })
}

/** Has a rule work on the latest items that wait for it (null: all of them; 0: none). */
export function useAskWaiting() {
  const invalidate = useInvalidateRules()
  return useMutation({
    mutationFn: ({ ruleId, latest }: { ruleId: string; latest: number }) =>
      unwrap(
        api.PUT('/api/v1/automation-rules/{rule_id}/waiting-items', {
          params: { path: { rule_id: ruleId } },
          body: { latest },
        }),
      ),
    onSuccess: usePutRule(),
    onSettled: () => invalidate(),
  })
}

/** Leaves alone the items that wait for a rule. */
export function useDropWaiting() {
  const invalidate = useInvalidateRules()
  return useMutation({
    mutationFn: (ruleId: string) =>
      unwrap(
        api.DELETE('/api/v1/automation-rules/{rule_id}/waiting-items', {
          params: { path: { rule_id: ruleId } },
        }),
      ),
    onSuccess: usePutRule(),
    onSettled: () => invalidate(),
  })
}

/** `onError` is heard also when the component that asked is gone, unlike the one of `mutate`. */
export function useRunNow({ onError }: { onError?: (error: Error) => void } = {}) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (ruleId: string) =>
      unwrap(
        api.POST('/api/v1/automation-rules/{rule_id}/run', {
          params: { path: { rule_id: ruleId } },
        }),
      ),
    onError,
    onSettled: (_, __, ruleId) =>
      queryClient.invalidateQueries({ queryKey: automationKeys.rule(ruleId) }),
  })
}

/** Creates a rule outside of the caches, such as the disabled copy a test runs on. */
export function createRule(workspaceId: string, body: RuleCreate): Promise<Rule> {
  return unwrap(
    api.POST('/api/v1/workspaces/{workspace_id}/automation-rules', {
      params: { path: { workspace_id: workspaceId } },
      body: body as unknown as Schemas['AutomationRuleCreate'],
    }),
  )
}

export async function dryRun(ruleId: string, itemId: string | null): Promise<DryRun> {
  return unwrap(
    api.POST('/api/v1/automation-rules/{rule_id}/dry-run', {
      params: { path: { rule_id: ruleId } },
      body: { item_id: itemId },
    }),
  )
}

/** Tries a rule that is not saved yet: what it would write, with nothing created and no owner taken. */
export async function dryRunUnsaved(
  workspaceId: string,
  body: Schemas['AutomationRuleDraft'],
  itemId: string | null,
): Promise<DryRun> {
  return unwrap(
    api.POST('/api/v1/workspaces/{workspace_id}/automation-rules/dry-run', {
      params: { path: { workspace_id: workspaceId } },
      body: { ...body, item_id: itemId } as unknown as Schemas['AutomationRuleDryRunRequest'],
    }),
  )
}

/**
 * The latest items a rule being written would match, newest first, among those
 * the person and the rule's owner can read. The server gives the items, not a count.
 */
export function useMatches(
  workspaceId: string,
  body: Schemas['AutomationRuleDraft'],
  limit: number,
  enabled = true,
) {
  return useQuery({
    queryKey: ['automations', 'matches', workspaceId, body, limit] as const,
    queryFn: () =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/automation-rules/matches', {
          params: { path: { workspace_id: workspaceId }, query: { limit } },
          body,
        }),
      ),
    enabled,
    retry: false,
    staleTime: 30_000,
    placeholderData: (previous) => previous,
  })
}

// --- Living blocks --------------------------------------------------------------

export function useLivingBlocks(pageId: string, refreshKey?: string, poll = false) {
  return useQuery({
    queryKey: [...automationKeys.blocks(pageId), refreshKey ?? ''],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/pages/{page_id}/living-blocks', {
          params: { path: { page_id: pageId } },
        }),
      ),
    placeholderData: (previous) => previous,
    staleTime: 10_000,
    refetchInterval: poll ? 3_000 : false,
  })
}

export function useCreateLivingBlock(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: LivingBlockCreate) =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/living-blocks', {
          params: { path: { page_id: pageId } },
          body: body as unknown as Schemas['AutomationLivingBlockCreate'],
        }),
      ),
    // The line it goes after may have been written a moment ago: its save is on the way.
    retry: (failures, error) =>
      failures < 6 && error instanceof ApiError && error.code === 'automation_rule.block_not_found',
    retryDelay: 800,
    onSettled: () => queryClient.invalidateQueries({ queryKey: automationKeys.all }),
  })
}

interface ShapeChange {
  shape: BlockShape
  /** Whether to write the block again in its new shape. */
  run: boolean
}

const shapeChange = (ruleId: string) => [...automationKeys.all, 'shape', ruleId]

/**
 * The shape a living block is being changed to, until the server's own is back. Read from the
 * running change itself: the editor may draw the block afresh in the middle of it.
 */
export function usePendingBlockShape(ruleId: string): BlockShape | undefined {
  return useMutationState({
    filters: { mutationKey: shapeChange(ruleId), exact: true, status: 'pending' },
    select: (mutation) => (mutation.state.variables as ShapeChange | undefined)?.shape,
  }).at(-1)
}

/**
 * Changes the shape of a living block and, when its rule runs, asks it to write again. What to
 * do of a failure is given here and not to `mutate`, whose callbacks are lost when the editor
 * draws the block afresh meanwhile.
 */
export function useSetBlockShape(
  ruleId: string,
  failed: { onError: (error: Error) => void; onRefreshError: (error: unknown) => void },
) {
  const invalidate = useInvalidateRules()
  return useMutation({
    mutationKey: shapeChange(ruleId),
    mutationFn: async ({ shape, run }: ShapeChange) => {
      const params = { path: { rule_id: ruleId } }
      // The shape alone: the rest of what the rule does stays as the server has it.
      await unwrap(
        api.PATCH('/api/v1/automation-rules/{rule_id}', {
          params,
          body: { living_block: { shape } },
        }),
      )
      if (!run) return { refreshError: null }
      try {
        await unwrap(api.POST('/api/v1/automation-rules/{rule_id}/run', { params }))
        return { refreshError: null }
      } catch (error) {
        // The shape is saved all the same: only its refresh has to be asked for again.
        return { refreshError: error }
      }
    },
    onSuccess: ({ refreshError }) => {
      if (refreshError) failed.onRefreshError(refreshError)
    },
    onError: failed.onError,
    // Kept pending until the block's own data says the new shape.
    onSettled: () => invalidate(),
  })
}

export function useDetachLivingBlock(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (ruleId: string) =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/living-blocks/{rule_id}/detach', {
          params: { path: { page_id: pageId, rule_id: ruleId } },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: automationKeys.all }),
  })
}
