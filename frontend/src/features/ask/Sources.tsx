import { ArrowUpRight, ShieldOff, Trash2 } from 'lucide-react'
import { useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useLevels } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { DotSeparator } from '@/components/ui/Citation'
import { iconXs } from '@/components/ui/icon'
import { plainText } from '@/features/memories/describe'
import { ItemIcon, TrustMark, useSourceName } from '@/features/memories/marks'
import { cn } from '@/lib/cn'
import { formatDate } from '@/lib/format'
import { sourceTitle } from './answer'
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
  /** The number highlighted by a citation under the pointer or the focus. */
  active: number | null
  onActive: (number: number | null) => void
  onOpen: (source: AskSource) => void
  /** While the answer is written: the numbers cited so far stand out. */
  cited?: number[]
  /** Passages shown instead of an answer: their excerpts open by default. */
  passages?: boolean
  title?: string
}

export function Sources({
  turnKey,
  sources,
  active,
  onActive,
  onOpen,
  cited,
  passages = false,
  title,
}: SourcesProps) {
  const { t } = useTranslation('ask')
  const rows = useLeavingRows(sources)
  const count = sources.filter((source) => source.state === 'available').length
  const headingId = `${turnKey}-sources`
  return (
    <section aria-labelledby={headingId} className="mt-6 border-t border-border pt-3">
      <div className="flex items-baseline justify-between gap-3 text-xs text-fg-subtle">
        <h3 id={headingId} className="font-semibold">
          {title ?? t('sources.title')}
        </h3>
        {count ? <span>{t('sources.count', { count })}</span> : null}
      </div>
      <ol className="mt-1.5 grid">
        {rows.map(({ source, leaving }, index) =>
          source.state === 'available' && source.number !== null ? (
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
          ) : (
            <Placeholder key={`hidden-${index}`} state={source.state} />
          ),
        )}
      </ol>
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
  expanded: boolean
}) {
  const { t, i18n } = useTranslation('ask')
  const sourceName = useSourceName()
  const { target, place, isPersonal } = useSourceTargets()
  const [more, setMore] = useState(false)
  const number = source.number!
  const where = place(source)
  const opens = target(source)
  const title = sourceTitle(source) || t('sources.untitled')
  // A fact is titled by its statement: the excerpt says it again only when the title is cut.
  const repeats = !source.title?.trim() && plainText(source.excerpt ?? '') === title
  const excerpt = repeats ? '' : (source.excerpt?.trim() ?? '')
  const [excerptRef, clipped] = useClamped(excerpt)

  const titleClasses =
    'min-w-0 truncate rounded-xs font-semibold text-fg underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus'
  const titleNode =
    opens.kind === 'link' ? (
      <Link to={opens.href} className={titleClasses}>
        {title}
      </Link>
    ) : opens.kind === 'panel' ? (
      <button
        type="button"
        onClick={() => onOpen(source)}
        className={cn(titleClasses, 'cursor-pointer text-left')}
        aria-haspopup="dialog"
      >
        {title}
      </button>
    ) : (
      <span className="min-w-0 truncate font-semibold">{title}</span>
    )

  return (
    <li
      id={id}
      aria-hidden={leaving || undefined}
      className={cn(
        'grid grid-rows-[1fr] transition-[grid-template-rows,opacity] duration-(--duration-slow) ease-out',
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
          '-mx-2 grid min-h-0 grid-cols-[1rem_minmax(0,1fr)] gap-x-2.5 rounded-md px-2 py-2 text-sm leading-snug',
          'transition-[background-color,opacity] duration-(--duration-fast) ease-out',
          active ? 'bg-muted' : 'hover:bg-subtle',
          dimmed && !active ? 'opacity-55' : undefined,
          leaving && 'overflow-hidden',
        )}
      >
        <span className="pt-px">
          <SourceNumber value={number} active={active} />
        </span>
        <div className="min-w-0">
          <div className="flex min-w-0 items-center gap-1.5">
            <ItemIcon item={source} className={cn(iconXs, 'shrink-0')} />
            {titleNode}
            {source.url ? (
              <a
                href={source.url}
                target="_blank"
                rel="noreferrer"
                className="ml-auto inline-flex shrink-0 items-center gap-0.5 rounded-xs text-xs font-semibold text-secondary-text underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-focus"
              >
                {t('sources.openOriginal', { source: sourceName(source.source_type ?? '') })}
                <ArrowUpRight aria-hidden className={iconXs} />
              </a>
            ) : null}
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs text-fg-subtle">
            {where ? (
              <>
                <span>{where}</span>
                <DotSeparator />
              </>
            ) : null}
            <span>
              {source.kind === 'fact'
                ? t('sources.fact')
                : source.kind === 'page'
                  ? t('sources.page')
                  : sourceName(source.source_type ?? '')}
            </span>
            {source.occurred_at ? (
              <>
                <DotSeparator />
                <span>{formatDate(source.occurred_at, i18n.language)}</span>
              </>
            ) : null}
            {source.level_rank !== null && source.workspace_id && !isPersonal(source) ? (
              <SourceLevel workspaceId={source.workspace_id} rank={source.level_rank} />
            ) : null}
            <TrustMark item={source} />
          </div>
          {excerpt ? (
            <div className="mt-1.5">
              <p
                ref={excerptRef}
                id={`${id}-excerpt`}
                className={cn(
                  'border-l-2 border-border-strong pl-2.5 text-fg-muted',
                  more ? undefined : expanded ? 'line-clamp-6' : 'line-clamp-2',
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
                  className="mt-0.5 ml-3 cursor-pointer rounded-xs text-xs font-semibold text-fg-subtle hover:text-fg focus-visible:outline-2 focus-visible:outline-focus"
                >
                  {more ? t('sources.less') : t('sources.more')}
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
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

function SourceLevel({ workspaceId, rank }: { workspaceId: string; rank: number }) {
  const level = useLevels(workspaceId).data?.find((item) => item.rank === rank)
  return level ? <LevelTag level={level} className="text-xs" /> : null
}

/** A source the person cannot open any more: says so, with nothing about it. */
function Placeholder({ state }: { state: AskSource['state'] }) {
  const { t } = useTranslation('ask')
  const Icon = state === 'removed' ? Trash2 : ShieldOff
  return (
    <li className="-mx-2 grid grid-cols-[1rem_minmax(0,1fr)] items-center gap-x-2.5 px-2 py-2 text-sm text-fg-subtle">
      <span className="grid h-4 min-w-4 place-items-center rounded-xs border border-dashed border-border-strong">
        <Icon aria-hidden className="size-2.5" />
      </span>
      <span>{state === 'removed' ? t('sources.removed') : t('sources.restricted')}</span>
    </li>
  )
}
