import type { QueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import { databaseKeys } from '@/features/databases/api'
import type { Assigned } from '@/features/home/feed'

/** Both completion and undo require the same mapping and the last row version read. */
export async function completeTask(client: QueryClient, row: Assigned) {
  const property = row.status_property
  if (!property || row.complete_status == null) return
  const write = async (version: number, value: Assigned['previous_status']) => {
    const result = await unwrap(
      api.PATCH('/api/v1/database-rows/{row_id}', {
        params: { path: { row_id: row.id } },
        body: {
          base_version: version,
          base_schema_version: row.schema_version,
          values: { [property]: value },
        },
      }),
    )
    await Promise.all(
      [databaseKeys.all, ['tasks'], ['home'], ['inbox']].map((queryKey) =>
        client.invalidateQueries({ queryKey }),
      ),
    )
    return result.version
  }
  const next = await write(row.version, row.complete_status)
  return async () => {
    await write(next, row.previous_status)
  }
}
