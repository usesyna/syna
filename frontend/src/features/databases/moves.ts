import { queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { useGroups } from '@/features/people/groups'
import { databaseKeys, waitForCellEdits } from './api'
import { useDatabaseContext } from './context'
import { rulesOf } from './model/statusRules'
import type { RuleHolder, RuleNames, StatusMove } from './model/statusRules'
import type { Property } from './model/types'

/** What the server answers about at most, in one go. */
const BATCH = 500

export interface Moves {
  /** By row; null when no status has rules: every change is allowed. */
  rows: Record<string, StatusMove[]> | null
  /** Where a new row may start; null as above. */
  start: StatusMove[] | null
}

/** Where the person may take the statuses with rules of these rows, and start new ones. */
export async function fetchMoves(
  client: QueryClient,
  databaseId: string,
  rowIds: string[],
  signal?: AbortSignal,
): Promise<Moves> {
  // An edit on its way may be what a move waits for, such as the name of who takes the task.
  const asked = new Set(rowIds)
  await waitForCellEdits(client, signal, (row) => asked.has(row.id))
  const all: Record<string, StatusMove[]> = {}
  for (let from = 0; ; from += BATCH) {
    const { rows, start } = await unwrap(
      api.POST('/api/v1/databases/{database_id}/rows/moves', {
        params: { path: { database_id: databaseId } },
        body: { row_ids: rowIds.slice(from, from + BATCH) },
        signal,
      }),
    )
    if (!rows) return { rows, start }
    Object.assign(all, rows)
    if (from + BATCH >= rowIds.length) return { rows: all, start }
  }
}

/** One question for the rows as they stand: forgotten once nobody looks, as anything of the
 * row or of the rules may change the answer. */
export function movesQuery(
  client: QueryClient,
  databaseId: string,
  rows: { id: string; value: unknown }[],
) {
  return queryOptions({
    queryKey: databaseKeys.moves(
      databaseId,
      rows.map(({ id, value }) => [id, value ?? null]),
    ),
    queryFn: ({ signal }) =>
      fetchMoves(
        client,
        databaseId,
        rows.map((row) => row.id),
        signal,
      ),
    staleTime: 0,
    gcTime: 0,
  })
}

/** Where a status with rules may go from here, for one row or for many. */
export function useMoves(databaseId: string, rows: { id: string; value: unknown }[], on: boolean) {
  const client = useQueryClient()
  return useQuery({
    ...movesQuery(client, databaseId, rows),
    enabled: on && rows.length > 0,
  })
}

/** Where a new row may start, asked once for a board with rules. */
export function useStarts(databaseId: string, on: boolean) {
  const client = useQueryClient()
  return useQuery({
    ...movesQuery(client, databaseId, []),
    enabled: on,
    gcTime: 60_000,
    staleTime: 60_000,
    select: (moves) => moves.start,
  })
}

const namesGroup = (one: RuleHolder): boolean =>
  one.kind === 'group' || (one.kind === 'all' && one.of.some(namesGroup))

/** The names of what the rules of a status are about, as the person knows them. */
export function useRuleNames(prop: Property | undefined, everyGroup = false): RuleNames {
  const { database, propertyById, members } = useDatabaseContext()
  const { i18n } = useTranslation()
  const asks = everyGroup || rulesOf(prop).some((rule) => rule.who.some(namesGroup))
  const groups = useGroups(database.workspace_id, asks).data
  return useMemo(() => {
    const joined = (type: 'conjunction' | 'disjunction') => (words: string[]) =>
      new Intl.ListFormat(i18n.language, { type }).format(words)
    return {
      property: (id) => propertyById(id)?.name,
      person: (id) => members.find((member) => member.user_id === id)?.name,
      group: (id) => groups?.find((group) => group.id === id)?.name,
      either: joined('disjunction'),
      list: joined('conjunction'),
    }
  }, [members, groups, i18n.language, propertyById])
}
