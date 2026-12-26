import { BellRing, CalendarDays, UserRound } from 'lucide-react'
import { useMe } from '@/api/hooks'
import { useMembers } from '@/features/people/api'
import {
  InvitedMark,
  InvitedState,
  invitedMatching,
  useInvitedPeople,
} from '@/features/people/invited'
import type { InvitedPerson } from '@/features/people/invited'
import { SuggestionMenu } from '@blocknote/core/extensions'
import { SuggestionMenuController, useBlockNoteEditor, useExtensionState } from '@blocknote/react'
import type { DefaultReactSuggestionItem, SuggestionMenuProps } from '@blocknote/react'
import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useProjects } from '@/api/hooks'
import { Kbd } from '@/components/ui/Kbd'
import { Spinner } from '@/components/ui/Spinner'
import { iconSm } from '@/components/ui/icon'
import { ItemIcon, ItemLevel, useTypeName } from '@/features/memories/marks'
import { suggest, suggestionPlace } from '@/features/search/api'
import type { MemoryKind } from '@/features/search/api'
import { cn } from '@/lib/cn'
import { pageKeys } from '../api'
import { PageIcon } from '../PageIcon'
import { recentPageIds } from '../recent'
import { useReferences } from './references'
import type { PageEditor } from './schema'
import { dateLabel, typedDates } from './typedDates'

export type PickerMode = 'all' | 'memory' | 'page'

const TRIGGER = '@'
// Fast enough to follow typing, slow enough to skip most keystrokes.
const TYPING_MS = 80
const RECENT = 5

// What the slash menu asked for, until the picker closes. One picker is open at a time.
let mode: PickerMode = 'all'
// What was typed after "@", for the hint shown while nothing is listed.
let lastQuery = ''

/** Opens the picker from a command, for citations or page links only. */
export function openReferencePicker(editor: PageEditor, next: Exclude<PickerMode, 'all'>) {
  mode = next
  editor.getExtension(SuggestionMenu)?.openSuggestionMenu(TRIGGER, {
    deleteTriggerCharacter: true,
    ignoreQueryLength: true,
  })
}

interface ReferenceItem extends DefaultReactSuggestionItem {
  key: string
  target: 'page' | 'memory' | 'person' | 'date'
  id: string
  kind?: MemoryKind
  sourceType?: string
  itemType?: string
  projectId?: string
  /** Who a date reminds. */
  remind?: string
  /** Where the server says it lives, for results; recent pages use the project list. */
  place?: string
  levelRank?: number
  /** Someone who has not joined yet. */
  invited?: InvitedPerson
  /** A page's emoji, when known. */
  pageIcon?: string | null
}

const MEMORY_KINDS: MemoryKind[] = ['source', 'fact']

/**
 * Active people whose name or email contains what is typed. The email is shown under
 * the name, so two people with the same name can be told apart.
 */
export function personReferences(
  members: Schemas['MemberOut'][],
  text: string,
  group: string,
): ReferenceItem[] {
  const needle = text.toLocaleLowerCase()
  return members
    .filter(
      (member) =>
        member.account_active &&
        member.status === 'active' &&
        [member.name, member.email].some((value) => value.toLocaleLowerCase().includes(needle)),
    )
    .slice(0, RECENT)
    .map((member) => ({
      key: `person-${member.user_id}`,
      target: 'person',
      id: member.user_id,
      title: member.name,
      place: member.email,
      group,
      onItemClick: () => {},
    }))
}

/** People invited who have not joined yet, for who sees the invitations. */
export function invitedReferences(
  choices: InvitedPerson[],
  text: string,
  group: string,
): ReferenceItem[] {
  return invitedMatching(choices, text)
    .slice(0, RECENT)
    .map((person) => ({
      key: `person-${person.id}`,
      target: 'person',
      id: person.id,
      title: person.email!,
      invited: person,
      group,
      onItemClick: () => {},
    }))
}

/** The dates a text stands for; with an hour, first the one that reminds who writes it. */
export function dateReferences(
  text: string,
  me: string | undefined,
  language: string,
  t: (key: 'date.group' | 'date.withReminder' | 'date.plain') => string,
  now = new Date(),
): ReferenceItem[] {
  return typedDates(text, now).flatMap((date) => {
    const coming = date.includes('T') && new Date(date) > now
    return (coming && me ? [me, ''] : ['']).map((remind) => ({
      key: `date-${date}-${remind}`,
      target: 'date' as const,
      id: date,
      title: dateLabel(date, language, now),
      remind,
      place: remind ? t('date.withReminder') : t('date.plain'),
      group: t('date.group'),
      onItemClick: () => {},
    }))
  })
}

/**
 * The "@" picker: pages and memories whose title starts like what is typed,
 * inserted as a page mention or a memory citation. Two keystrokes to a citation.
 */
export function ReferenceMenu() {
  const { t, i18n } = useTranslation('pages')
  const { t: tPeople } = useTranslation('people')
  const me = useMe().data?.user.id
  const editor = useBlockNoteEditor() as unknown as PageEditor
  const references = useReferences()
  const queryClient = useQueryClient()
  const workspace = references?.workspace
  const members = useMembers(workspace?.id ?? '', Boolean(workspace)).data
  const { choices } = useInvitedPeople(workspace)
  // The mode chosen in the slash menu lasts until the picker closes.
  const open = useExtensionState(SuggestionMenu, {
    selector: (state) => Boolean(state?.show) && state?.triggerCharacter === TRIGGER,
  })
  useEffect(() => {
    if (!open) mode = 'all'
  }, [open])

  const getItems = useCallback(
    async (query: string): Promise<ReferenceItem[]> => {
      lastQuery = query
      if (!workspace || !references) return []
      const text = query.trim()
      if (!text) {
        if (mode === 'memory') return []
        const pages = await Promise.all(
          recentPageIds(workspace.id)
            .filter((id) => id !== references.pageId)
            .slice(0, RECENT)
            .map((id) =>
              queryClient
                .fetchQuery({
                  queryKey: pageKeys.page(id),
                  queryFn: () =>
                    unwrap(
                      api.GET('/api/v1/pages/{page_id}', { params: { path: { page_id: id } } }),
                    ),
                  staleTime: 60_000,
                })
                .catch(() => null),
            ),
        )
        return pages
          .filter((page) => page && !page.trashed_at)
          .map((page) => ({
            key: `page-${page!.id}`,
            target: 'page' as const,
            id: page!.id,
            title: page!.title || t('untitled'),
            pageIcon: page!.icon,
            group: t('references.recent'),
            projectId: page!.project_id,
            levelRank: page!.level_rank,
            onItemClick: () => {},
          }))
      }
      await new Promise((resolve) => setTimeout(resolve, TYPING_MS))
      const kinds =
        mode === 'memory' ? MEMORY_KINDS : mode === 'page' ? ['page' as const] : undefined
      const people =
        mode === 'all'
          ? [
              ...personReferences(members ?? [], text, t('references.people')),
              ...invitedReferences(choices, text, tPeople('invited.group')),
            ]
          : []
      const dates = mode === 'all' ? dateReferences(text, me, i18n.language, t) : []
      try {
        const found = await suggest({ q: text, workspaceId: workspace.id, kinds, limit: 8 })
        const items: ReferenceItem[] = found
          .filter((item) => item.page_id !== references.pageId)
          .map((item) =>
            item.page_id
              ? {
                  key: `page-${item.page_id}`,
                  target: 'page',
                  id: item.page_id,
                  title: item.title,
                  pageIcon: item.icon,
                  group: t('references.pages'),
                  projectId: item.project_id,
                  place: suggestionPlace(item, workspace.id),
                  levelRank: item.level_rank,
                  onItemClick: () => {},
                }
              : {
                  key: `memory-${item.item_id}`,
                  target: 'memory',
                  id: item.item_id,
                  title: item.title,
                  group: t('references.memories'),
                  kind: item.kind,
                  sourceType: item.source_type,
                  itemType: item.item_type,
                  projectId: item.project_id,
                  place: suggestionPlace(item, workspace.id),
                  levelRank: item.level_rank,
                  onItemClick: () => {},
                },
          )
        // Pages first, then memories, keeping the order of relevance inside each.
        return [
          ...dates,
          ...people,
          ...items.filter((item) => item.target === 'page'),
          ...items.filter((item) => item.target === 'memory'),
        ]
      } catch {
        return [...dates, ...people]
      }
    },
    [workspace, references, queryClient, members, choices, me, i18n.language, t, tPeople],
  )

  const insert = useCallback(
    (item: ReferenceItem) => {
      if (item.target === 'date') {
        editor.insertInlineContent([
          { type: 'dateMention', props: { date: item.id, remind: item.remind ?? '' } },
          ' ',
        ])
        return
      }
      if (item.target === 'person') {
        editor.insertInlineContent([{ type: 'userMention', props: { userId: item.id } }, ' '])
        return
      }
      references?.remember(item.id, {
        title: item.title,
        kind: item.kind,
        sourceType: item.sourceType,
      })
      editor.insertInlineContent([
        item.target === 'page'
          ? { type: 'pageMention', props: { pageId: item.id } }
          : { type: 'memoryCitation', props: { itemId: item.id } },
        ' ',
      ])
    },
    [editor, references],
  )

  if (!references) return null
  return (
    <SuggestionMenuController
      triggerCharacter={TRIGGER}
      getItems={getItems}
      onItemClick={insert}
      suggestionMenuComponent={ReferenceList}
    />
  )
}

function ReferenceList({
  items,
  loadingState,
  selectedIndex,
  onItemClick,
}: SuggestionMenuProps<ReferenceItem>) {
  const { t } = useTranslation('pages')
  const references = useReferences()
  const typeName = useTypeName()
  const projects = useProjects(references?.workspace.id).data
  const projectName = new Map(projects?.map((project) => [project.id, project.name]))
  const personal = references?.workspace.kind === 'personal'
  const current = mode
  const loading = loadingState !== 'loaded'
  const selected = Math.min(selectedIndex ?? 0, items.length - 1)

  return (
    <div
      id="bn-suggestion-menu"
      role="listbox"
      aria-label={
        current === 'memory'
          ? t('references.cite')
          : current === 'page'
            ? t('references.link')
            : t('references.label')
      }
      className="w-88 max-w-[calc(100vw-1rem)] overflow-hidden glass rounded-lg text-sm text-fg"
    >
      {current !== 'all' ? (
        <div className="border-b border-glass-divider px-3 py-2 text-xs font-semibold text-fg-muted">
          {current === 'memory' ? t('references.cite') : t('references.link')}
        </div>
      ) : null}
      <div className="max-h-80 overflow-y-auto p-1">
        {items.map((item, index) => {
          const header =
            current === 'all' && (index === 0 || items[index - 1]!.group !== item.group)
          return (
            <div key={item.key}>
              {header ? (
                <div
                  className="px-2 pt-2 pb-1 text-xs font-semibold text-fg-subtle"
                  role="presentation"
                >
                  {item.group}
                </div>
              ) : null}
              <div
                id={`bn-suggestion-menu-item-${index}`}
                role="option"
                aria-selected={index === selected}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => onItemClick?.(item)}
                className={cn(
                  'flex min-h-9 cursor-pointer items-center gap-2.5 rounded-md px-2 py-1 transition-colors duration-(--duration-fast)',
                  index === selected ? 'bg-glass-accent' : 'hover:bg-glass-hover',
                )}
              >
                {item.target === 'date' ? (
                  item.remind ? (
                    <BellRing aria-hidden className={iconSm} />
                  ) : (
                    <CalendarDays aria-hidden className={iconSm} />
                  )
                ) : item.invited ? (
                  <InvitedMark />
                ) : item.target === 'person' ? (
                  <UserRound aria-hidden className={iconSm} />
                ) : item.target === 'page' ? (
                  <PageIcon
                    kind="doc"
                    icon={item.pageIcon}
                    className={cn(iconSm, 'shrink-0 text-fg-subtle')}
                  />
                ) : (
                  <ItemIcon
                    item={{ kind: item.kind, source_type: item.sourceType }}
                    className={cn(iconSm, 'shrink-0')}
                  />
                )}
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">{item.title}</span>
                  <span className="block truncate text-xs text-fg-subtle">
                    {[
                      item.target === 'memory'
                        ? typeName({ kind: item.kind, item_type: item.itemType })
                        : null,
                      item.place ?? (item.projectId ? projectName.get(item.projectId) : null),
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                  </span>
                </span>
                {item.invited ? <InvitedState person={item.invited} /> : null}
                {personal || item.levelRank === undefined ? null : (
                  <ItemLevel rank={item.levelRank} plain className="shrink-0 text-xs" />
                )}
              </div>
            </div>
          )
        })}
        {items.length === 0 ? (
          <div
            className="flex min-h-9 items-center gap-2 px-2 py-2 text-fg-subtle"
            role="presentation"
          >
            {loading ? <Spinner /> : null}
            {loading
              ? t('references.searching')
              : lastQuery.trim()
                ? t('references.empty')
                : current === 'memory'
                  ? t('references.typeMemory')
                  : t('references.type')}
          </div>
        ) : null}
      </div>
      <div className="flex items-center gap-3 border-t border-glass-divider px-3 py-1.5 text-xs text-fg-subtle">
        <span className="inline-flex items-center gap-1">
          <Kbd>↑</Kbd>
          <Kbd>↓</Kbd>
        </span>
        <span className="inline-flex items-center gap-1">
          <Kbd>↵</Kbd>
          {t('references.insert')}
        </span>
        {loading && items.length ? <Spinner className="ml-auto" /> : null}
      </div>
    </div>
  )
}
