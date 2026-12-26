import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { dateLabel, typedDates } from '@/features/pages/editor/typedDates'
import { suggest, suggestionPlace, useDebouncedValue } from '@/features/search/api'
import { databaseKeys, linkablePages } from './api'
import { useDatabaseContext } from './context'
import { toIsoDay } from './model/dates'
import type { MentionValue } from './model/types'

/** Something to mention, with what tells it from another of the same name. */
export interface MentionChoice extends MentionValue {
  hint?: string
}

const PEOPLE = 5

/**
 * What a text may stand for: days, people of the workspace, and the pages, rows and databases
 * of any project the reader can open. Nothing typed offers today and some pages of the project.
 */
export function useMentionChoices(text: string): {
  days: MentionChoice[]
  people: MentionChoice[]
  pages: MentionChoice[]
  loading: boolean
} {
  const { i18n } = useTranslation()
  const { workspace, database, members } = useDatabaseContext()
  const typed = text.trim()
  const query = useDebouncedValue(typed, 150)
  const pages = useQuery({
    queryKey: databaseKeys.mentionPicker(workspace.id, database.id, query),
    queryFn: async ({ signal }): Promise<MentionChoice[]> => {
      if (!query) {
        const recent = await linkablePages(database.id, '', signal)
        return recent.slice(0, 8).map((page) => ({
          id: page.id,
          kind: 'doc',
          title: page.title,
          icon: page.icon,
        }))
      }
      const found = await suggest(
        { q: query, workspaceId: workspace.id, kinds: ['page'], limit: 12 },
        signal,
      )
      return found
        .filter((item) => item.page_id)
        .map((item) => ({
          id: item.page_id!,
          // A search does not tell the kind: the cell learns it once written.
          kind: 'doc',
          title: item.title,
          icon: item.icon ?? null,
          hint: suggestionPlace(item, workspace.id),
        }))
    },
    staleTime: 10_000,
    placeholderData: keepPreviousData,
  })
  const needle = typed.toLocaleLowerCase()
  const days = typed
    ? typedDates(typed).filter((day) => !day.includes('T'))
    : [toIsoDay(new Date())]
  return {
    days: days.map((day) => ({
      id: day,
      kind: 'date',
      title: dateLabel(day, i18n.language),
      icon: null,
    })),
    people: members
      .filter((member) =>
        [member.name, member.email].some((value) => value.toLocaleLowerCase().includes(needle)),
      )
      .slice(0, PEOPLE)
      .map((member) => ({
        id: `@${member.user_id}`,
        kind: 'person',
        title: member.name,
        icon: null,
        hint: member.email,
      })),
    pages: pages.data ?? [],
    loading: pages.isFetching,
  }
}
