import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { isAdminRole } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'

export type Rule = Schemas['AutomationRuleOut']
export type Run = Schemas['AutomationRunOut']
export type DryRun = Schemas['AutomationDryRun']
export type Overview = Schemas['AutomationOverview']
export type OverviewRule = Schemas['AutomationOverviewRule']
export type LivingBlock = Schemas['AutomationLivingBlockOut']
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
  rules: (workspaceId: string) => ['automations', 'rules', workspaceId] as const,
  overview: (workspaceId: string) => ['automations', 'overview', workspaceId] as const,
  rule: (ruleId: string) => ['automations', 'rule', ruleId] as const,
  runs: (ruleId: string, limit: number) => ['automations', 'rule', ruleId, 'runs', limit] as const,
  blocks: (pageId: string) => ['automations', 'blocks', pageId] as const,
  timeZone: (workspaceId: string) => ['automations', 'time-zone', workspaceId] as const,
}

/** Actions that act on one memory item at a time; the others write a page region. */
export const ITEM_ACTIONS: readonly ActionType[] = [
  'summarise',
  'extract_facts',
  'classify',
  'notify',
  'connection_action',
]
/** Actions that need a model to run. */
export const MODEL_ACTIONS: readonly ActionType[] = [
  'summarise',
  'extract_facts',
  'classify',
  'living_block',
]
/** Actions that only make sense in reaction to an event. */
export const EVENT_ONLY_ACTIONS: readonly ActionType[] = ['notify', 'connection_action']

export function isItemAction(type: ActionType): boolean {
  return ITEM_ACTIONS.includes(type)
}

export function useRules(workspaceId: string) {
  return useQuery({
    queryKey: automationKeys.rules(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/automation-rules', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
  })
}

export function useOverview(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: automationKeys.overview(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/automation-overview', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    enabled,
    refetchInterval: 30_000,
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

/**
 * The time zone scheduled rules run in. Only admins can read the workspace
 * settings; for everyone else it is unknown and the caller falls back.
 */
export function useTimeZone(workspace: Workspace): string | null {
  const admin = isAdminRole(workspace.role)
  const query = useQuery({
    queryKey: automationKeys.timeZone(workspace.id),
    queryFn: async () =>
      (
        await unwrap(
          api.GET('/api/v1/workspaces/{workspace_id}/settings', {
            params: { path: { workspace_id: workspace.id } },
          }),
        )
      ).time_zone,
    enabled: admin,
    staleTime: 5 * 60_000,
  })
  return admin ? (query.data ?? null) : null
}

/** Keeps every list, overview and detail of rules in step after a change. */
export function useInvalidateRules() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: automationKeys.all })
}

/** Writes a changed rule into the caches at once, so switches and states respond immediately. */
export function usePutRule() {
  const queryClient = useQueryClient()
  return (rule: Rule) => {
    queryClient.setQueryData(automationKeys.rule(rule.id), rule)
    queryClient.setQueryData<Rule[]>(automationKeys.rules(rule.workspace_id), (rules) =>
      rules?.map((item) => (item.id === rule.id ? rule : item)),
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

type RuleCommand = 'restore-default' | 'take-ownership' | 'resume'

/** Restore a default, take a rule over, or resume a paused one: each answers the rule. */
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
      return unwrap(api.POST('/api/v1/automation-rules/{rule_id}/resume', options))
    },
    onSuccess: put,
    onSettled: () => invalidate(),
  })
}

export function useRunNow() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (ruleId: string) =>
      unwrap(
        api.POST('/api/v1/automation-rules/{rule_id}/run', {
          params: { path: { rule_id: ruleId } },
        }),
      ),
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

export function useLivingBlocks(pageId: string, refreshKey?: string) {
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
    onSettled: () => queryClient.invalidateQueries({ queryKey: automationKeys.all }),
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
