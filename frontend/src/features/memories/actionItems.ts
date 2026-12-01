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
const TRANSCRIPT = /^##\s+transcript\s*#*\s*$/i
const CHECKLIST = /^\s*[-*]\s+\[[ xX]\]\s/

/**
 * The text of a meeting before and after its "Action items" section, the one the
 * server reads the proposals from. The list replaces the first `count` items (the ones
 * the server proposed, lines that continue them included); whatever else the section
 * holds is kept. Null when there is no section before the transcript.
 */
export function aroundActionItems(
  body: string,
  count: number,
): { before: string; after: string } | null {
  const lines = body.split('\n')
  const transcript = lines.findIndex((line) => TRANSCRIPT.test(line))
  const start = lines.findIndex((line) => SECTION.test(line))
  if (start < 0 || (transcript >= 0 && transcript < start)) return null
  const next = lines.findIndex((line, index) => index > start && /^#{1,2}\s/.test(line))
  const end = next < 0 ? lines.length : next
  const kept: string[] = []
  let replaced = 0
  let continuing = false
  for (const line of lines.slice(start + 1, end)) {
    if (CHECKLIST.test(line) && replaced < count) {
      replaced += 1
      continuing = true
    } else if (continuing && line.trim() && !/^#{3,}\s/.test(line) && !CHECKLIST.test(line)) {
      // A line that goes on with the item before it.
    } else {
      continuing = false
      kept.push(line)
    }
  }
  return {
    before: lines.slice(0, start).join('\n'),
    after: [...kept, ...lines.slice(end)].join('\n'),
  }
}
