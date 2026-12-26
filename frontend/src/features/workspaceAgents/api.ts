import { useMemo } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useReadsWorkspace } from '@/api/hooks'
import { botKeys } from '@/features/bots/api'

export type Agent = Schemas['AgentOut']
export type AgentDetail = Schemas['AgentDetail']
export type AgentSetup = Schemas['AgentSetup']
export type AgentSave = Schemas['AgentSave']
export type AgentCreate = Schemas['AgentCreate']
export type AgentSchedule = Schemas['AgentSchedule']
export type AgentModel = Schemas['AgentModelOut']
export type AgentEvent = NonNullable<AgentSetup['event']>
export type AgentRun = Schemas['AgentRunOut']
export type AgentRunDetail = Schemas['AgentRunDetail']
export type AgentTarget = Schemas['AgentTarget']
export type AgentTemplate = Schemas['AgentTemplateOut']
type Language = NonNullable<AgentCreate['language']>
export type Ability = AgentSetup['abilities'][number]

export const agentKeys = {
  all: ['workspace-agents'] as const,
  list: (workspaceId: string) => ['workspace-agents', 'list', workspaceId] as const,
  templates: (workspaceId: string, language: Language) =>
    ['workspace-agents', 'templates', workspaceId, language] as const,
  agent: (agentId: string) => ['workspace-agents', 'agent', agentId] as const,
  runs: (agentId: string) => ['workspace-agents', 'runs', agentId] as const,
  run: (runId: string) => ['workspace-agents', 'run', runId] as const,
}

/** While an agent works its page follows it. */
const FOLLOW_MS = 3_000

export const isActive = (run: Pick<AgentRun, 'status'>) =>
  run.status === 'queued' || run.status === 'running'

export function useAgents(workspaceId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: agentKeys.list(workspaceId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/agents', {
          params: { path: { workspace_id: workspaceId! } },
        }),
      ),
    enabled: useReadsWorkspace(workspaceId) && enabled,
    staleTime: 60_000,
    retry: false,
  })
}

/** The agents people may call by name: on, with a model, and set to answer. */
export function useCallableAgents(workspaceId: string | undefined): Agent[] {
  const { data } = useAgents(workspaceId)
  return useMemo(
    () =>
      !data || data.unavailable
        ? []
        : data.agents.filter((agent) => agent.enabled && agent.on_mention && !agent.unavailable),
    [data],
  )
}

/** The language the interface is in, for the texts the server writes. */
export function useTextLanguage(): Language {
  return useTranslation().i18n.language.startsWith('it') ? 'it' : 'en'
}

/** The ready examples, with their instructions in the language of the interface. */
export function useAgentTemplates(workspaceId: string, enabled: boolean) {
  const language = useTextLanguage()
  return useQuery({
    queryKey: agentKeys.templates(workspaceId, language),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/agent-templates', {
          params: { path: { workspace_id: workspaceId }, query: { language } },
        }),
      ),
    enabled,
    staleTime: Infinity,
  })
}

export function useAgent(agentId: string) {
  return useQuery({
    queryKey: agentKeys.agent(agentId),
    queryFn: () =>
      unwrap(api.GET('/api/v1/agents/{agent_id}', { params: { path: { agent_id: agentId } } })),
    retry: false,
  })
}

export function useAgentRuns(agentId: string, limit: number) {
  const queryClient = useQueryClient()
  const queryKey = [...agentKeys.runs(agentId), limit]
  return useQuery({
    queryKey,
    queryFn: async () => {
      const before = queryClient.getQueryData<{ runs: AgentRun[] }>(queryKey)
      const now = await unwrap(
        api.GET('/api/v1/agents/{agent_id}/runs', {
          params: { path: { agent_id: agentId }, query: { limit } },
        }),
      )
      // A run that ended changed what the agent spent, and may have paused it.
      if (before?.runs.some(isActive) && !now.runs.some(isActive))
        void queryClient.invalidateQueries({ queryKey: agentKeys.agent(agentId) })
      return now
    },
    placeholderData: (previous) => previous,
    refetchInterval: ({ state }) => (state.data?.runs.some(isActive) ? FOLLOW_MS : false),
  })
}

export function useAgentRun(runId: string, active: boolean) {
  return useQuery({
    // How it ended is another answer than how it goes.
    queryKey: [...agentKeys.run(runId), active],
    queryFn: () =>
      unwrap(api.GET('/api/v1/agent-runs/{run_id}', { params: { path: { run_id: runId } } })),
    refetchInterval: active ? FOLLOW_MS : false,
  })
}

/** Every change of an agent refreshes its page, the list and the accounts of the chat. */
export function useAgentActions(workspaceId: string) {
  const queryClient = useQueryClient()
  const refresh = async (detail?: AgentDetail) => {
    if (detail) queryClient.setQueryData(agentKeys.agent(detail.id), detail)
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: agentKeys.all }),
      queryClient.invalidateQueries({ queryKey: botKeys.list(workspaceId) }),
    ])
  }
  return {
    create: async (body: AgentCreate) => {
      const made = await unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/agents', {
          params: { path: { workspace_id: workspaceId } },
          body,
        }),
      )
      await refresh(made)
      return made
    },
    save: async (agentId: string, body: AgentSave) =>
      refresh(
        await unwrap(
          api.PUT('/api/v1/agents/{agent_id}', { params: { path: { agent_id: agentId } }, body }),
        ),
      ),
    turn: async (agentId: string, enabled: boolean) =>
      refresh(
        await unwrap(
          api.PUT('/api/v1/agents/{agent_id}/enabled', {
            params: { path: { agent_id: agentId } },
            body: { enabled },
          }),
        ),
      ),
    /** For who looks after AI and costs, who changes nothing else of it. */
    limit: async (agentId: string, monthly_budget_usd: string) =>
      refresh(
        await unwrap(
          api.PUT('/api/v1/agents/{agent_id}/budget', {
            params: { path: { agent_id: agentId } },
            body: { monthly_budget_usd },
          }),
        ),
      ),
    remove: async (agentId: string) => {
      await unwrap(
        api.DELETE('/api/v1/agents/{agent_id}', { params: { path: { agent_id: agentId } } }),
      )
      queryClient.removeQueries({ queryKey: agentKeys.agent(agentId) })
      await queryClient.invalidateQueries({ queryKey: agentKeys.list(workspaceId) })
      await queryClient.invalidateQueries({ queryKey: botKeys.list(workspaceId) })
    },
    start: async (agentId: string) => {
      await unwrap(
        api.POST('/api/v1/agents/{agent_id}/runs', { params: { path: { agent_id: agentId } } }),
      )
      await queryClient.invalidateQueries({ queryKey: agentKeys.runs(agentId) })
    },
    stop: async (run: Pick<AgentRun, 'id' | 'agent_id'>) => {
      await unwrap(
        api.POST('/api/v1/agent-runs/{run_id}/stop', { params: { path: { run_id: run.id } } }),
      )
      await queryClient.invalidateQueries({ queryKey: agentKeys.runs(run.agent_id) })
      await queryClient.invalidateQueries({ queryKey: agentKeys.run(run.id) })
    },
  }
}

export function useUndoChange(runId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (index: number) =>
      unwrap(
        api.POST('/api/v1/agent-runs/{run_id}/changes/{index}/undo', {
          params: { path: { run_id: runId, index } },
        }),
      ),
    onSuccess: (run) => queryClient.setQueryData([...agentKeys.run(runId), false], run),
  })
}
