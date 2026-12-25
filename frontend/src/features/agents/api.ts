import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'

export const agentKeys = { config: ['mcp', 'client-config'] as const }

/** How an agent reaches this instance: whether the server is on and its real address. */
export function useClientConfig() {
  return useQuery({
    queryKey: agentKeys.config,
    queryFn: () => unwrap(api.GET('/api/v1/mcp/client-config')),
  })
}

export const agentActivityKey = ['mcp', 'activity'] as const
export type AgentActivityKind = 'write' | 'feedback' | 'revoke'

export function useAgentActivity(
  {
    token_id,
    kind,
    cursor,
    limit,
  }: { token_id?: string; kind?: AgentActivityKind; cursor?: string; limit?: number } = {},
  enabled = true,
) {
  const query = { token_id, kind, cursor, limit }
  return useQuery({
    queryKey: [...agentActivityKey, query],
    queryFn: () => unwrap(api.GET('/api/v1/mcp/activity', { params: { query } })),
    enabled,
  })
}

export const claudeBindingsKey = ['claude-code', 'bindings'] as const

export function useClaudeBindings(enabled = true, refetchInterval?: number) {
  return useQuery({
    queryKey: claudeBindingsKey,
    queryFn: () => unwrap(api.GET('/api/v1/mcp/claude-code/bindings')),
    enabled,
    refetchInterval,
  })
}
