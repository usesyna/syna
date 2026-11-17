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
