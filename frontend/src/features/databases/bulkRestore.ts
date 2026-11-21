import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { api, isApiError, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { invalidatePages } from '@/features/pages/api'
import { fetchRow, invalidateRows } from './api'

const CHUNK = 500

/**
 * Takes rows of one database out of the trash together. It is all or nothing for
 * each batch of 500: when one row is gone for good or out of reach, none is restored.
 */
export async function bulkRestoreRows(
  databaseId: string,
  rowIds: string[],
  expectedTrashedAt?: Record<string, string>,
): Promise<void> {
  for (let start = 0; start < rowIds.length; start += CHUNK) {
    const batch = rowIds.slice(start, start + CHUNK)
    await unwrap(
      api.POST('/api/v1/databases/{database_id}/rows/bulk-restore', {
        params: { path: { database_id: databaseId } },
        body: {
          row_ids: batch,
          expected_trashed_at: expectedTrashedAt
            ? Object.fromEntries(batch.map((id) => [id, expectedTrashedAt[id]!]))
            : undefined,
        },
      }),
    )
  }
}

/** Why rows could not be restored together, and what to do about it. */
export function bulkRestoreMessage(error: unknown, t: TFunction<'databases'>): string {
  if (isApiError(error, 404)) return t('trash.restoreNone')
  if (isApiError(error, 409)) return t('trash.databaseTrashed')
  return errorMessage(error)
}

/**
 * Restores trashed rows, whichever databases they belong to: each is asked for its
 * database first, and the rows of one database go back in one request.
 */
export function useRestoreTrashedRows() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (rowIds: string[]) => {
      const details = await Promise.allSettled(rowIds.map((id) => fetchRow(id)))
      const found = details.flatMap((item) => (item.status === 'fulfilled' ? [item.value] : []))
      // A row already gone for good: the same answer as the server's, before anything is sent.
      if (found.length !== rowIds.length) throw new MissingRows()
      const byDatabase = new Map<string, string[]>()
      for (const row of found) {
        byDatabase.set(row.database_id, [...(byDatabase.get(row.database_id) ?? []), row.id])
      }
      let restored = 0
      try {
        for (const [databaseId, ids] of byDatabase) {
          await bulkRestoreRows(databaseId, ids)
          restored += ids.length
          void invalidateRows(queryClient, databaseId)
        }
      } catch (error) {
        throw new PartlyRestored(error, restored)
      }
      return restored
    },
    onSettled: () => invalidatePages(queryClient),
  })
}

class MissingRows extends Error {}

/** A batch failed after others went through: what was restored stays so. */
export class PartlyRestored extends Error {
  constructor(
    readonly reason: unknown,
    readonly restored: number,
  ) {
    super('Some rows were restored before the error')
  }
}

export function restoreFailure(error: unknown, t: TFunction<'databases'>): string {
  if (error instanceof MissingRows) return t('trash.restoreNone')
  if (error instanceof PartlyRestored) {
    const why = bulkRestoreMessage(error.reason, t)
    return error.restored ? `${t('trash.restoredBefore', { count: error.restored })} ${why}` : why
  }
  return bulkRestoreMessage(error, t)
}
