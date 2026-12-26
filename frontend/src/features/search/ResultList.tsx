import { ArrowUpRight, GitCompareArrows, Lock } from 'lucide-react'
import type { KeyboardEvent, RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useWorkspaces } from '@/api/hooks'
import { DotSeparator } from '@/components/ui/Citation'
import { iconXs } from '@/components/ui/icon'
import { skeletonClasses } from '@/components/ui/Skeleton'
import { usePrefetchItem } from '@/features/memories/api'
import {
  ItemIcon,
  ItemLevel,
  TrustMark,
  useSourceName,
  useTypeName,
} from '@/features/memories/marks'
import { DerivedFrom, OutdatedMark, ScanMark } from '@/features/memories/summary'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { PageIcon } from '@/features/pages/PageIcon'
import { VerificationMark } from '@/features/pages/VerificationMark'
import { cn } from '@/lib/cn'
import { formatDateTime, formatRelative } from '@/lib/format'
import type { SearchHit } from './api'
import { cleanSnippet, HighlightedTitle, Snippet } from './Snippet'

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

type HrefTarget = Pick<SearchHit, 'item_id'> &
  Partial<Pick<SearchHit, 'page_id' | 'whiteboard_id' | 'project_id' | 'workspace_id'>>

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
          hrefOf={(target) => hrefFor({ ...hit, page_id: null, whiteboard_id: null, ...target })}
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
  hrefOf,
  selected,
  showWorkspace,
  onOpen,
}: {
  hit: SearchHit
  index: number
  words: string[]
  href: string | null
  /** Where another item leads: a fact of the same place, or a source of this one. */
  hrefOf: (target: HrefTarget) => string | null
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
  // A fact is titled by its statement: the passage found in it reads as its title.
  const statement = hit.kind === 'fact' && !hit.title?.trim() && hit.snippet.length > 0
  const title =
    hit.title?.trim() ||
    (statement
      ? cleanSnippet(hit.snippet)
          .map((part) => part.text)
          .join('')
          .trim()
      : '') ||
    t('results.untitled')
  const source = sourceName(hit.source_type)

  return (
    <li className="group/result relative border-b border-border">
      {href ? (
        <Link
          to={href}
          data-result={index}
          // A fact's statement is already its name: it is not read out twice.
          aria-describedby={statement ? undefined : `result-${hit.item_id}`}
          aria-current={selected ? 'true' : undefined}
          onClick={onOpen}
          onMouseEnter={() => hit.page_id || hit.whiteboard_id || prefetch(hit.item_id)}
          onFocus={() => hit.page_id || hit.whiteboard_id || prefetch(hit.item_id)}
          className={cn(
            'absolute inset-0 outline-none',
            'transition-colors duration-(--duration-fast) ease-out hover:bg-subtle',
            'focus-visible:bg-subtle focus-visible:shadow-[inset_2px_0_0_var(--color-focus)]',
            selected &&
              'bg-[color-mix(in_srgb,var(--color-secondary-soft)_62%,var(--color-surface))] hover:bg-secondary-soft focus-visible:bg-secondary-soft',
          )}
        >
          <span className="sr-only">{title}</span>
        </Link>
      ) : null}
      <div className="pointer-events-none relative grid grid-cols-[auto_minmax(0,1fr)_auto] gap-x-3 px-4 py-3 sm:px-8">
        {hit.whiteboard_id ? (
          <BoardIcon icon={hit.icon} className="mt-0.5 size-4 shrink-0" />
        ) : hit.page_id && hit.icon ? (
          <PageIcon kind="doc" icon={hit.icon} className="mt-0.5 shrink-0" />
        ) : (
          <ItemIcon item={hit} className="mt-0.5 shrink-0" />
        )}
        <div className="min-w-0">
          {statement ? (
            // The link reads the statement out; without one, it is read here.
            <div aria-hidden={href ? true : undefined}>
              <Snippet parts={hit.snippet} className="text-md leading-snug font-semibold text-fg" />
            </div>
          ) : (
            <>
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
            </>
          )}
          <p className="mt-1.5 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs text-fg-subtle">
            {[
              `${showWorkspace ? `${hit.workspace_name} › ` : ''}${hit.project_name}`,
              hit.kind === 'source' ? `${source} · ${typeName(hit)}` : typeName(hit),
              hit.author_name,
            ]
              .filter(Boolean)
              .map((part, index) => (
                // On a phone the author gives way, so the line never wraps after a dot.
                <span
                  key={index}
                  className={cn(
                    'flex min-w-0 items-center gap-1.5',
                    part === hit.author_name && 'max-sm:hidden',
                  )}
                >
                  {index ? <DotSeparator /> : null}
                  <span className="truncate">{part}</span>
                </span>
              ))}
            {personal ? null : (
              <ItemLevel
                rank={hit.level_rank}
                workspaceId={hit.workspace_id}
                plain
                className="ml-1.5"
              />
            )}
            {hit.private ? (
              <span className="inline-flex items-center gap-1" title={t('results.privateHelp')}>
                <Lock aria-hidden className={iconXs} />
                {t('results.private')}
              </span>
            ) : null}
            {hit.page_verification ? (
              <VerificationMark state={hit.page_verification} />
            ) : (
              <TrustMark item={hit} />
            )}
            <OutdatedMark item={hit} />
            {hit.from_scan ? <ScanMark /> : null}
          </p>
          <DerivedFrom
            className="mt-1"
            sources={hit.derived_from}
            link={(source, sourceTitle) => {
              const to = hrefOf(source)
              return to ? (
                <Link
                  to={to}
                  onClick={onOpen}
                  className="pointer-events-auto relative max-w-64 truncate font-semibold text-secondary-text hover:underline"
                >
                  {sourceTitle}
                </Link>
              ) : (
                <span className="max-w-64 truncate">{sourceTitle}</span>
              )
            }}
          />
          {hit.contradictions.length ? (
            // Of two facts that disagree, the newer ranks first when it is known: each names the other, even
            // when it is on a page further down.
            <ul className="mt-1.5 grid gap-0.5 text-xs text-fg-muted">
              {hit.contradictions.map((entry) => {
                const other = hrefOf({ item_id: entry.item_id })
                const side = entry.newer === null ? 'Other' : entry.newer ? 'Newer' : 'Older'
                return (
                  <li key={entry.item_id} className="flex flex-wrap items-center gap-x-1.5">
                    <GitCompareArrows aria-hidden className={cn(iconXs, 'shrink-0')} />
                    <span>{t(`results.contradiction.${entry.relation}${side}`)}</span>
                    {other ? (
                      <Link
                        to={other}
                        onClick={onOpen}
                        className="pointer-events-auto relative font-semibold text-secondary-text hover:underline"
                      >
                        {t(`results.contradiction.see${side}`)}
                      </Link>
                    ) : null}
                  </li>
                )
              })}
            </ul>
          ) : null}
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
          className="grid grid-cols-[auto_minmax(0,1fr)_auto] gap-x-3 border-b border-border px-4 py-3 sm:px-8"
          style={{ opacity: 1 - index * 0.12 }}
        >
          <span className={cn(skeletonClasses, 'mt-0.5 size-4')} />
          <span className="grid gap-2 pt-1">
            <span
              className={cn(skeletonClasses, 'h-3.5')}
              style={{ width: `${[54, 38, 61, 45, 33, 50][index % 6]}%` }}
            />
            <span className={cn(skeletonClasses, 'h-2.5 w-11/12')} />
            <span className={cn(skeletonClasses, 'h-2.5 w-2/3')} />
            <span className={cn(skeletonClasses, 'mt-1 h-2 w-40')} />
          </span>
          <span className={cn(skeletonClasses, 'mt-1 h-2.5 w-10')} />
        </div>
      ))}
    </div>
  )
}
