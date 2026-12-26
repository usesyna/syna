import { useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import { queryKeys } from '@/api/hooks'
import { adminKeys } from '@/features/admin/api'
import type { InstanceSettings } from '@/features/admin/api'
import { linkedKeys } from '@/features/linked/api'

/** Changes settings of the whole server; what the server tells everyone follows. */
export function useChangeInstance() {
  const queryClient = useQueryClient()
  return async (changes: Partial<InstanceSettings>): Promise<InstanceSettings> => {
    const settings = await unwrap(api.PATCH('/api/v1/instance/settings', { body: changes }))
    queryClient.setQueryData(adminKeys.settings, settings)
    await queryClient.invalidateQueries({ queryKey: queryKeys.instance })
    // A list of allowed servers ends the links to the others.
    if ('linking' in changes || 'linking_hosts' in changes)
      await queryClient.invalidateQueries({ queryKey: linkedKeys.servers })
    return settings
  }
}
