import { ArrowUpRight, Lock } from 'lucide-react'
import type { KeyboardEvent, RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useWorkspaces } from '@/api/hooks'
import { iconSm, iconXs } from '@/components/ui/icon'
import { usePrefetchItem } from '@/features/memories/api'
import {
  ItemIcon,
  ItemLevel,
  TrustMark,
  useSourceName,
  useTypeName,
} from '@/features/memories/marks'
import { cn } from '@/lib/cn'
import { formatDateTime, formatRelative } from '@/lib/format'
import type { SearchHit } from './api'
import { HighlightedTitle, Snippet } from './Snippet'

interface ResultListProps {
  hits: SearchHit[]
  /** The words of the query, emphasised in titles. */
  words: string[]
  /** Where a result leads, or null when it cannot be opened from here. */
  hrefFor: (hit: SearchHit) => string | null
  selectedId: string | null
  /** Shows where each result lives: several workspaces are searched. */
  showWorkspace: boolean
  /** Called when a result is opened, to remember the search. */
  onOpen: () => void
  /** Where Arrow Up from the first result goes back to. */
  inputRef: RefObject<HTMLInputElement | null>
  listRef: RefObject<HTMLOListElement | null>
}

/** Moves the keyboard to a result by index. */
export function focusResult(list: HTMLElement | null, index: number) {
  list?.querySelector<HTMLElement>(`[data-result="${index}"]`)?.focus()
}

export function ResultList({
  hits,
  words,
  hrefFor,
  selectedId,
  showWorkspace,
  onOpen,
  inputRef,
  listRef,
}: ResultListProps) {
  const { t } = useTranslation('search')

  function onKeyDown(event: KeyboardEvent<HTMLOListElement>) {
    const target = event.target as HTMLElement
    const index = Number(target.dataset.result ?? -1)
    if (index < 0) return
    const down = event.key === 'ArrowDown' || event.key === 'j'
    const up = event.key === 'ArrowUp' || event.key === 'k'
    if (down || up) {
      event.preventDefault()
      if (up && index === 0) inputRef.current?.focus()
      else focusResult(listRef.current, Math.min(hits.length - 1, index + (down ? 1 : -1)))
    } else if (event.key === 'o' && !event.metaKey && !event.ctrlKey) {
      const url = hits[index]?.url
      if (url) {
        event.preventDefault()
        window.open(url, '_blank', 'noopener,noreferrer')
      }
    }
  }

  return (
    <ol ref={listRef} aria-label={t('results.label')} onKeyDown={onKeyDown} className="grid">
      {hits.map((hit, index) => (
        <ResultRow
          key={hit.item_id}
          hit={hit}
          index={index}
          words={words}
          href={hrefFor(hit)}
          selected={hit.item_id === selectedId}
          showWorkspace={showWorkspace}
          onOpen={onOpen}
        />
      ))}
    </ol>
  )
}

function ResultRow({
  hit,
  index,
  words,
  href,
  selected,
  showWorkspace,
  onOpen,
}: {
  hit: SearchHit
  index: number
  words: string[]
  href: string | null
  selected: boolean
  showWorkspace: boolean
  onOpen: () => void
}) {
  const { t, i18n } = useTranslation('search')
  const sourceName = useSourceName()
  const typeName = useTypeName()
  const prefetch = usePrefetchItem()
  const personal =
    useWorkspaces().find((workspace) => workspace.id === hit.workspace_id)?.kind === 'personal'
  const title = hit.title?.trim() || t('results.untitled')
  const source = sourceName(hit.source_type)

  return (
    <li className="group/result relative border-b border-border">
      {href ? (
        <Link
          to={href}
          data-result={index}
          aria-describedby={`result-${hit.item_id}`}
          aria-current={selected ? 'true' : undefined}
          onClick={onOpen}
          onMouseEnter={() => hit.page_id || prefetch(hit.item_id)}
          onFocus={() => hit.page_id || prefetch(hit.item_id)}
          className={cn(
            'absolute inset-0 outline-none',
            'transition-colors duration-(--duration-fast) ease-out hover:bg-subtle',
            'focus-visible:bg-subtle focus-visible:shadow-[inset_2px_0_0_var(--color-focus)]',
            selected &&
              'bg-secondary-soft shadow-[inset_2px_0_0_var(--color-secondary)] hover:bg-secondary-soft focus-visible:bg-secondary-soft',
          )}
        >
          <span className="sr-only">{title}</span>
        </Link>
      ) : null}
      <div className="pointer-events-none relative grid grid-cols-[auto_minmax(0,1fr)_auto] gap-x-3 px-5 py-3 sm:px-8">
        <ItemIcon item={hit} className={cn(iconSm, 'mt-1 shrink-0')} />
        <div className="min-w-0">
          <p
            aria-hidden
            className={cn(
              'truncate text-md leading-snug font-semibold text-fg',
              !hit.title && 'font-normal text-fg-muted',
            )}
          >
            <HighlightedTitle title={title} words={words} />
          </p>
          <Snippet parts={hit.snippet} id={`result-${hit.item_id}`} className="mt-0.5" />
          <p className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-subtle">
            <span className="min-w-0 truncate">
              {showWorkspace ? `${hit.workspace_name} › ` : ''}
              {hit.project_name}
            </span>
            <span aria-hidden>·</span>
            <span>{hit.kind === 'source' ? `${source} · ${typeName(hit)}` : typeName(hit)}</span>
            {hit.author_name ? (
              <>
                <span aria-hidden>·</span>
                <span className="truncate">{hit.author_name}</span>
              </>
            ) : null}
            {personal ? null : (
              <ItemLevel
                rank={hit.level_rank}
                workspaceId={hit.workspace_id}
                plain
                className="ml-0.5"
              />
            )}
            {hit.private ? (
              <span className="inline-flex items-center gap-1" title={t('results.privateHelp')}>
                <Lock aria-hidden className={iconXs} />
                {t('results.private')}
              </span>
            ) : null}
            <TrustMark item={hit} />
          </p>
        </div>
        <div className="flex flex-col items-end gap-1.5">
          <time
            dateTime={hit.occurred_at}
            title={formatDateTime(hit.occurred_at, i18n.language)}
            className="text-xs whitespace-nowrap text-fg-subtle tabular-nums"
          >
            {formatRelative(hit.occurred_at, i18n.language)}
          </time>
          {hit.url ? (
            <a
              href={hit.url}
              target="_blank"
              rel="noreferrer"
              tabIndex={-1}
              aria-label={t('results.openInSource', { source })}
              title={t('results.openInSourceHint', { source })}
              className={cn(
                'pointer-events-auto inline-flex items-center gap-0.5 rounded-xs px-1 py-0.5 text-xs font-semibold text-secondary-text',
                'opacity-0 transition-opacity duration-(--duration-fast) group-focus-within/result:opacity-100 group-hover/result:opacity-100 pointer-coarse:opacity-100 hover:underline',
              )}
            >
              <span className="hidden sm:inline">{source}</span>
              <ArrowUpRight aria-hidden className={iconXs} />
            </a>
          ) : null}
        </div>
      </div>
    </li>
  )
}

/** Rows shaped like results while the first ones load, so nothing jumps when they arrive. */
export function ResultSkeleton({ rows = 6 }: { rows?: number }) {
  const { t } = useTranslation()
  return (
    <div aria-busy>
      <span className="sr-only">{t('ui.loading')}</span>
      {Array.from({ length: rows }, (_, index) => (
        <div
          key={index}
          className="grid grid-cols-[auto_minmax(0,1fr)_auto] gap-x-3 border-b border-border px-5 py-3 sm:px-8"
          style={{ opacity: 1 - index * 0.12 }}
        >
          <span className="mt-1 size-3.5 rounded-xs bg-muted" />
          <span className="grid gap-2 pt-1">
            <span
              className="h-3.5 rounded-xs bg-muted"
              style={{ width: `${[54, 38, 61, 45, 33, 50][index % 6]}%` }}
            />
            <span className="h-2.5 w-11/12 rounded-xs bg-muted" />
            <span className="h-2.5 w-2/3 rounded-xs bg-muted" />
            <span className="mt-1 h-2 w-40 rounded-xs bg-muted" />
          </span>
          <span className="mt-1 h-2.5 w-10 rounded-xs bg-muted" />
        </div>
      ))}
    </div>
  )
}
