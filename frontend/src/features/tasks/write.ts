import type { QueryClient } from '@tanstack/react-query'
import { api, ApiError, unwrap } from '@/api/client'
import { databaseKeys } from '@/features/databases/api'
import type { Assigned } from '@/features/home/feed'
import type { Task } from './group'

export async function completeTask(client: QueryClient, row: Assigned) {
  const property = row.status_property
  if (!property || row.complete_status == null) return
  return writeTaskValue(client, row, property, row.complete_status, row.previous_status)
}

export async function setTaskStatus(client: QueryClient, row: Task, value: string) {
  if (!row.status?.editable) return
  return writeTaskValue(client, row, row.status.property_id, value, row.status.value)
}

/** Undo writes the prior value against the version returned by the original write. */
async function writeTaskValue(
  client: QueryClient,
  row: Assigned,
  property: string,
  value: Assigned['previous_status'],
  previous: Assigned['previous_status'],
) {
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
  const next = await write(row.version, value).catch(async (error: unknown) => {
    // Something else of the row changed since the list was read, such as its title: what the
    // person decided still stands, unless the status itself is no longer what they saw.
    if (!(error instanceof ApiError) || error.code !== 'database.conflict') throw error
    const now = await unwrap(
      api.GET('/api/v1/database-rows/{row_id}', { params: { path: { row_id: row.id } } }),
    )
    const same = (now.values[property] || null) === (previous || null)
    if (!same || now.version === row.version) throw error
    return write(now.version, value)
  })
  return async () => {
    await write(next, previous)
  }
}
