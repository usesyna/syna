import { History, Search } from 'lucide-react'
import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { iconSm } from '@/components/ui/icon'
import { ItemIcon, useTypeName } from '@/features/memories/marks'
import { PageIcon } from '@/features/pages/PageIcon'
import type { PaletteCommand, PaletteSearchProps } from '@/features/shell/CommandPalette'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { paths } from '@/lib/paths'
import { suggestionPlace, useDebouncedValue, useSuggestions } from './api'
import { useTargetLinks } from './links'
import { savedSearch, searchParamsFor } from './params'
import { recentSearches, rememberSearch } from './recent'

// Fast enough to follow typing, slow enough to skip most keystrokes.
const TYPING_MS = 90

/** Pages and memories whose title matches what is typed in the palette, and the way to the search screen. */
export function PaletteSearch({ query, onResults }: PaletteSearchProps) {
  const { t } = useTranslation('search')
  const { t: tPages } = useTranslation('pages')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const navigate = useNavigate()
  const typeName = useTypeName()
  const linkTo = useTargetLinks([workspace.id])
  const typed = query.trim()
  const settled = useDebouncedValue(typed, TYPING_MS)
  const suggestions = useSuggestions({ q: settled, workspaceId: workspace.id, limit: 10 })
  const items = settled ? suggestions.data : undefined
  const loading = Boolean(typed) && (settled !== typed || suggestions.isFetching)

  // Typed operators (kind:fact) become filters, as they do on the search screen.
  const searchHref = (text: string) => {
    const params = searchParamsFor(text).toString()
    return params ? `${paths.search(workspace.slug)}?${params}` : paths.search(workspace.slug)
  }
  const results = (() => {
    const go = (href: string) => () => void navigate(href)
    if (!typed) {
      const commands: PaletteCommand[] = recentSearches(workspace.id).map((value) => ({
        id: `search-recent-${value}`,
        label: value,
        group: t('palette.recentSearches'),
        icon: <History aria-hidden />,
        href: searchHref(value),
        onSelect: go(searchHref(value)),
      }))
      commands.push({
        id: 'search-open',
        label: t('palette.openSearch'),
        group: tCommon('palette.goTo'),
        icon: <Search aria-hidden />,
        keywords: ['search', 'find', 'cerca', 'trova'],
        href: paths.search(workspace.slug),
        onSelect: go(paths.search(workspace.slug)),
      })
      return { commands, loading: false }
    }
    const commands: PaletteCommand[] = []
    // Pages first, then memories, each in the order of the suggestions.
    const sorted = [...(items ?? [])].sort(
      (a, b) => Number(!(a.page_id ?? a.whiteboard_id)) - Number(!(b.page_id ?? b.whiteboard_id)),
    )
    for (const item of sorted) {
      const href = linkTo(item)
      if (!href) continue
      const board = Boolean(item.whiteboard_id)
      const page = Boolean(item.page_id) || board
      commands.push({
        // The same id as the recent pages of the palette, so a page is listed once.
        id: board
          ? `whiteboard-${item.whiteboard_id}`
          : page
            ? `page-${item.page_id}`
            : `memory-${item.item_id}`,
        label: item.title,
        group: page ? t('palette.pages') : t('palette.memories'),
        icon: board ? (
          <BoardIcon icon={item.icon} className={iconSm} />
        ) : page ? (
          <PageIcon kind="doc" icon={item.icon} className={iconSm} />
        ) : (
          <ItemIcon item={item} className={iconSm} />
        ),
        hint: [
          page ? null : typeName(item),
          suggestionPlace(item, workspace.id),
          item.page_verification ? tPages(`verification.state.${item.page_verification}`) : null,
        ]
          .filter(Boolean)
          .join(' · '),
        href,
        onSelect: go(href),
      })
    }
    const everywhere = searchHref(typed)
    const footer: PaletteCommand = {
      id: 'search-everywhere',
      label: t('palette.everywhere', { query: typed }),
      group: t('palette.search'),
      icon: <Search aria-hidden />,
      href: everywhere,
      onSelect: () => {
        rememberSearch(workspace.id, savedSearch(typed))
        void navigate(everywhere)
      },
    }
    return { commands, footer, loading }
  })()

  // Reported only when what is shown changes: the callbacks are rebuilt on every render.
  const reported = useRef('')
  const signature = JSON.stringify([
    typed,
    results.loading,
    results.commands.map((command) => [command.id, command.label, command.hint, command.href]),
  ])
  useEffect(() => {
    if (signature === reported.current) return
    reported.current = signature
    onResults(results)
  })
  return null
}
