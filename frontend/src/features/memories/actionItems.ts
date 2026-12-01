import { useMutation, useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { memoryKeys, useInvalidateMemory } from './api'

export type MeetingActions = Schemas['MeetingActions']
export type ActionProposal = Schemas['ActionProposal']
export type ActionTarget = Schemas['ActionTarget']

/** Under the memory keys, so everything that changes a memory refreshes these too. */
export const meetingActionKeys = {
  item: (itemId: string) => [...memoryKeys.item(itemId), 'action-items'] as const,
}

/** The action items a meeting proposes, and the trackers they can go to. */
export function useMeetingActions(itemId: string, enabled: boolean) {
  return useQuery({
    queryKey: meetingActionKeys.item(itemId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/memory/items/{item_id}/action-items', {
          params: { path: { item_id: itemId } },
        }),
      ),
    enabled,
    staleTime: 15_000,
  })
}

interface Approval {
  databaseId: string
  id: string
  title: string
  values: Record<string, unknown>
}

/** Approves one proposal: the person who does creates its row in the tracker. */
export function useApproveAction(itemId: string) {
  const invalidate = useInvalidateMemory()
  return useMutation({
    mutationFn: ({ databaseId, id, title, values }: Approval) =>
      unwrap(
        api.POST('/api/v1/memory/items/{item_id}/action-items', {
          params: { path: { item_id: itemId } },
          body: { database_id: databaseId, items: [{ id, title, values }] },
        }),
      ),
    onSettled: () => invalidate(),
  })
}

const SECTION = /^##\s+action items\s*#*\s*$/i

/**
 * The text of a meeting before and after its "Action items" section, the one the
 * server reads the proposals from: the list replaces it. Null when there is none.
 */
export function aroundActionItems(body: string): { before: string; after: string } | null {
  const lines = body.split('\n')
  const start = lines.findIndex((line) => SECTION.test(line))
  if (start < 0) return null
  const next = lines.findIndex((line, index) => index > start && /^#{1,2}\s/.test(line))
  return {
    before: lines.slice(0, start).join('\n'),
    after: next < 0 ? '' : lines.slice(next).join('\n'),
  }
}
