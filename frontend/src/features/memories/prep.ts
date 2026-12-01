import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { memoryKeys } from './api'

export type MeetingPrep = Schemas['MeetingPrep']
export type PrepSource = Schemas['PrepSource']

// The calendar connectors whose events get a prep page.
const CALENDARS = new Set(['google_calendar'])

/** Whether an item is a meeting of a calendar, which has a prep page. */
export function isCalendarEvent(item: { kind: string; item_type: string; source_type: string }) {
  return item.kind === 'source' && item.item_type === 'event' && CALENDARS.has(item.source_type)
}

/** Under the memory keys, so everything that changes a memory refreshes the prep too. */
export const meetingPrepKeys = {
  item: (itemId: string) => [...memoryKeys.item(itemId), 'prep'] as const,
}

/** What the memory knows before a meeting, gathered for the reader with their access. */
export function useMeetingPrep(itemId: string, enabled: boolean) {
  return useQuery({
    queryKey: meetingPrepKeys.item(itemId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/memory/items/{item_id}/prep', {
          params: { path: { item_id: itemId } },
        }),
      ),
    enabled,
    staleTime: 60_000,
  })
}

/** When a meeting happens, in the reader's language: its day alone when it lasts all day. */
export function meetingTime(
  prep: Pick<MeetingPrep, 'start' | 'end' | 'all_day'>,
  language: string,
): string | null {
  if (!prep.start) return null
  if (prep.all_day) {
    return new Intl.DateTimeFormat(language, { dateStyle: 'full', timeZone: 'UTC' }).format(
      new Date(`${prep.start}T00:00:00Z`),
    )
  }
  const start = new Date(prep.start)
  const day = new Intl.DateTimeFormat(language, { dateStyle: 'full' }).format(start)
  const time = new Intl.DateTimeFormat(language, { timeStyle: 'short' })
  const until = prep.end ? `–${time.format(new Date(prep.end))}` : ''
  return `${day}, ${time.format(start)}${until}`
}
