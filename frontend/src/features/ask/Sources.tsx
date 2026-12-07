import { ArrowUpRight, ChevronDown } from 'lucide-react'
import { useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useLevels } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { Kbd } from '@/components/ui/Kbd'
import { iconXs } from '@/components/ui/icon'
import { plainText } from '@/features/memories/describe'
import { ItemIcon, useSourceName } from '@/features/memories/marks'
import { cn } from '@/lib/cn'
import { formatDate } from '@/lib/format'
import { sourceTitle } from './answer'
import { VerificationMark } from '@/features/pages/VerificationMark'
import { DerivedFrom, OutdatedMark, isOutdated } from '@/features/memories/summary'
import type { AskSource } from './api'
import { useLeavingRows } from './leaving'
import { useSourceTargets } from './sourceLinks'

/** The number every citation of a source shares, in the text and in the list. */
export function SourceNumber({ value, active }: { value: number; active?: boolean }) {
  return (
    <span
      aria-hidden
      className={cn(
        'inline-grid h-4 min-w-4 place-items-center rounded-xs px-0.75 text-2xs leading-none font-bold tabular-nums',
        'transition-colors duration-(--duration-fast) ease-out',
        active ? 'bg-secondary-soft text-secondary-text' : 'bg-muted text-fg-muted',
      )}
    >
      {value}
    </span>
  )
}

interface SourcesProps {
  /** For ids that tie citations to their source. */
  turnKey: string
  sources: AskSource[]
  unavailable?: boolean
  /** The number highlighted by a citation under the pointer or the focus. */
  active: number | null
  onActive: (number: number | null) => void
  onOpen: (source: AskSource) => void
  /** While the answer is written: the numbers cited so far stand out. */
  cited?: number[]
  /** Passages shown instead of an answer: their excerpts show, and the list starts open. */
  passages?: boolean
  /** Starts with the list open; otherwise it is folded into one line. */
  defaultOpen?: boolean
  /** Accessible name of the list. */
  title?: string
  /** Answers show their processing level separately. */
  showLevel?: boolean
}

/** The source of the highest level among those that show a level. */
export function highestSource(
  sources: AskSource[],
  isPersonal: (source: AskSource) => boolean,
): AskSource | null {
  let top: AskSource | null = null
  for (const source of sources) {
    if (source.state !== 'available' || source.level_rank === null || !source.workspace_id) continue
    if (isPersonal(source)) continue
    if (!top || source.level_rank > (top.level_rank ?? 0)) top = source
  }
  return top
}

/**
 * The sources of an answer, folded into one line that still says how many
 * there are and the highest level among them; the list opens under it.
 */
export function Sources({
  turnKey,
  sources,
  unavailable = false,
  active,
  onActive,
  onOpen,
  cited,
  passages = false,
  defaultOpen = passages,
  title,
  showLevel = true,
}: SourcesProps) {
  const { t } = useTranslation('ask')
  const { isPersonal } = useSourceTargets()
  const [open, setOpen] = useState(defaultOpen)
  const rows = useLeavingRows(sources)
  const available = sources.filter((source) => source.state === 'available').length
  const highest = showLevel ? highestSource(sources, isPersonal) : null
  const listId = `${turnKey}-sources`

  return (
    <section aria-label={title ?? t('sources.title')} className="mt-2.5">
      <div className="flex min-h-(--control-xs) flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-subtle">
        {available ? (
          <button
            type="button"
            aria-expanded={open}
            aria-controls={listId}
            onClick={() => setOpen((value) => !value)}
            className="-ml-1 inline-flex h-(--control-xs) cursor-pointer items-center gap-1 rounded-xs pr-1.5 pl-1 font-semibold text-fg-muted transition-colors duration-(--duration-fast) ease-out hover:bg-subtle hover:text-fg focus-visible:shadow-focus focus-visible:outline-none"
          >
            {t('sources.count', { count: available })}
            <ChevronDown
              aria-hidden
              className={cn(
                iconXs,
                'transition-transform duration-(--duration-fast) ease-out',
                open && 'rotate-180',
              )}
            />
          </button>
        ) : null}
        {highest?.workspace_id && highest.level_rank !== null ? (
          <span className="inline-flex items-center gap-1.5">
            {t('sources.upTo')}{' '}
            <AskLevel workspaceId={highest.workspace_id} rank={highest.level_rank} />
          </span>
        ) : null}
      </div>
      <div id={listId} hidden={!open}>
        <ol className="mt-1 border-t border-border">
          {rows.map(({ source, leaving }) =>
            source.state === 'available' && source.number !== null && !(unavailable && leaving) ? (
              <SourceRow
                key={source.number}
                id={`${turnKey}-source-${source.number}`}
                source={source}
                active={active === source.number}
                dimmed={cited !== undefined && !cited.includes(source.number)}
                leaving={leaving}
                onActive={onActive}
                onOpen={onOpen}
                expanded={passages}
              />
            ) : null,
          )}
        </ol>
      </div>
      {unavailable ? (
        <p className="mt-1.5 text-xs text-fg-muted">{t('sources.unavailable')}</p>
      ) : null}
    </section>
  )
}

function SourceRow({
  id,
  source,
  active,
  dimmed,
  leaving,
  onActive,
  onOpen,
  expanded,
}: {
  id: string
  source: AskSource
  active: boolean
  dimmed: boolean
  /** No longer among the sources: it folds away instead of vanishing. */
  leaving: boolean
  onActive: (number: number | null) => void
  onOpen: (source: AskSource) => void
  /** Passages: the excerpt shows under the row. */
  expanded: boolean
}) {
  const { t, i18n } = useTranslation('ask')
  const sourceName = useSourceName()
  const { target, place, isPersonal } = useSourceTargets()
  const [more, setMore] = useState(false)
  const number = source.number!
  const opens = target(source)
  const title = sourceTitle(source) || t('sources.untitled')
  // A fact is titled by its statement: the excerpt says it again only when the title is cut.
  const repeats = !source.title?.trim() && plainText(source.excerpt ?? '') === title
  const excerpt = expanded && !repeats ? (source.excerpt?.trim() ?? '') : ''
  const [excerptRef, clipped] = useClamped(excerpt)
  const kind =
    source.kind === 'fact'
      ? t('sources.fact')
      : source.kind === 'page'
        ? t('sources.page')
        : sourceName(source.source_type ?? '')
  const meta = [
    place(source),
    kind,
    source.occurred_at ? formatDate(source.occurred_at, i18n.language) : null,
  ]
    .filter(Boolean)
    .join(' · ')

  const titleClasses =
    'min-w-0 truncate rounded-xs text-left font-medium text-fg underline-offset-2 hover:underline focus-visible:shadow-focus focus-visible:outline-none'
  const titleNode =
    opens.kind === 'link' ? (
      <Link to={opens.href} className={titleClasses}>
        {title}
      </Link>
    ) : opens.kind === 'panel' ? (
      <button
        type="button"
        onClick={() => onOpen(source)}
        className={cn(titleClasses, 'cursor-pointer')}
        aria-haspopup="dialog"
      >
        {title}
      </button>
    ) : (
      <span className="min-w-0 truncate font-medium">{title}</span>
    )

  return (
    <li
      id={id}
      aria-hidden={leaving || undefined}
      className={cn(
        'grid grid-rows-[1fr] border-b border-border transition-[grid-template-rows,opacity] duration-(--duration-slow) ease-out',
        leaving && 'grid-rows-[0fr] opacity-0',
      )}
    >
      <div
        data-active={active || undefined}
        onMouseEnter={() => onActive(number)}
        onMouseLeave={() => onActive(null)}
        onFocus={() => onActive(number)}
        onBlur={() => onActive(null)}
        className={cn(
          'grid min-h-0 grid-cols-[auto_auto_minmax(0,1fr)_auto] items-center gap-x-2 px-1 text-sm',
          'sm:grid-cols-[auto_auto_minmax(calc(var(--space-16)*2),1fr)_minmax(0,max-content)_auto]',
          'transition-[background-color,opacity] duration-(--duration-fast) ease-out',
          active ? 'bg-subtle' : 'hover:bg-subtle',
          dimmed && !active ? 'opacity-55' : undefined,
          leaving && 'overflow-hidden',
        )}
      >
        <SourceNumber value={number} active={active} />
        <ItemIcon item={source} className={cn(iconXs, 'shrink-0')} />
        <span className="min-w-0 self-center py-1.5">
          <span className="flex min-w-0 items-center">{titleNode}</span>
          {isOutdated(source) ? (
            <OutdatedMark item={source} unverified />
          ) : (
            <VerificationMark state={source.verification_state ?? 'unverified'} />
          )}
          <DerivedFrom
            sources={source.derived_from ?? []}
            link={(derived, derivedTitle) => {
              const original: AskSource = {
                ...source,
                item_id: derived.item_id,
                kind: derived.kind,
                workspace_id: derived.workspace_id,
                project_id: derived.project_id,
                page_id: derived.page_id,
                whiteboard_id: derived.whiteboard_id,
                conversation_id: null,
                title: derived.title,
                url: derived.url,
                source_type: derived.source_type,
                excerpt: null,
                derived_from: [],
                needs_redo: false,
                possibly_stale: false,
              }
              const goes = target(original)
              const classes =
                'max-w-48 truncate rounded-xs font-medium text-secondary-text hover:underline focus-visible:shadow-focus focus-visible:outline-none'
              return goes.kind === 'link' ? (
                <Link to={goes.href} className={classes}>
                  {derivedTitle}
                </Link>
              ) : goes.kind === 'panel' ? (
                <button
                  type="button"
                  onClick={() => onOpen(original)}
                  className={cn(classes, 'cursor-pointer')}
                  aria-haspopup="dialog"
                >
                  {derivedTitle}
                </button>
              ) : (
                <span className="max-w-48 truncate">{derivedTitle}</span>
              )
            }}
          />
        </span>
        <span className="flex min-w-0 items-center justify-end gap-1.5 text-xs text-fg-subtle max-sm:hidden">
          {/* The key that opens it, from the answer the keyboard is on. */}
          {active && number <= 9 ? <Kbd aria-hidden>{number}</Kbd> : null}
          <span className="truncate">{meta}</span>
          {source.url ? (
            <a
              href={source.url}
              target="_blank"
              rel="noreferrer"
              aria-label={t('sources.openOriginal', {
                source: sourceName(source.source_type ?? ''),
              })}
              title={t('sources.openOriginal', { source: sourceName(source.source_type ?? '') })}
              className="inline-grid size-(--control-xs) shrink-0 place-items-center rounded-xs text-secondary-text transition-colors duration-(--duration-fast) ease-out hover:bg-muted focus-visible:shadow-focus focus-visible:outline-none"
            >
              <ArrowUpRight aria-hidden className={iconXs} />
            </a>
          ) : null}
        </span>
        <span className="flex justify-end">
          {source.level_rank !== null && source.workspace_id && !isPersonal(source) ? (
            <AskLevel workspaceId={source.workspace_id} rank={source.level_rank} />
          ) : null}
        </span>
        {excerpt ? (
          <div className="col-start-3 -col-end-1 pb-2">
            <p
              ref={excerptRef}
              id={`${id}-excerpt`}
              className={cn(
                'border-l-2 border-border-strong pl-2.5 text-fg-muted',
                more ? undefined : 'line-clamp-4',
              )}
            >
              {excerpt}
            </p>
            {clipped || more ? (
              <button
                type="button"
                aria-expanded={more}
                aria-controls={`${id}-excerpt`}
                onClick={() => setMore((value) => !value)}
                className="mt-0.5 ml-3 cursor-pointer rounded-xs text-xs font-semibold text-fg-subtle hover:text-fg focus-visible:shadow-focus focus-visible:outline-none"
              >
                {more ? t('sources.less') : t('sources.more')}
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
    </li>
  )
}

/** Whether a clamped excerpt hides part of its text, at the width it has now. */
function useClamped(text: string) {
  const ref = useRef<HTMLParagraphElement>(null)
  const [cut, setCut] = useState(false)
  useLayoutEffect(() => {
    const element = ref.current
    if (!element) return
    const measure = () => setCut(element.scrollHeight > element.clientHeight + 1)
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [text])
  return [ref, cut] as const
}

export function AskLevel({ workspaceId, rank }: { workspaceId: string; rank: number }) {
  const level = useLevels(workspaceId).data?.find((item) => item.rank === rank)
  return level ? <LevelTag level={level} plain className="text-xs" /> : null
}
