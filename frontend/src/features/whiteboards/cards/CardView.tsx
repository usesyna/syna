import { ArrowUpRight, PanelRight } from 'lucide-react'
import { createContext, useContext } from 'react'
import type { CSSProperties } from 'react'
import { useTranslation } from 'react-i18next'
import { Skeleton } from '@/components/ui/Skeleton'
import { Removed, Restricted } from '@/features/embeds/parts'
import { ItemLevel } from '@/features/memories/marks'
import { PageIcon } from '@/features/pages/PageIcon'
import { cn } from '@/lib/cn'
import { BoardIcon } from '../BoardIcon'
import type { CardTarget } from './links'
import { cardState, titleSize, TITLE_ONLY_ZOOM } from './state'
import type { BoardCard } from './state'

export interface CardsValue {
  /** What the server says of each target, by id. */
  cards: ReadonlyMap<string, BoardCard>
  /** An answer is on its way: a card not listed yet waits for it. */
  waiting: boolean
  open: (target: CardTarget) => void
  restore: (card: BoardCard) => void
  restoring: string | null
  /** Readers have no selection: the open button is always there for them. */
  viewOnly: boolean
}

export const CardsContext = createContext<CardsValue | null>(null)

function KindIcon({ card, className }: { card: BoardCard | CardTarget; className?: string }) {
  const icon = 'icon' in card ? card.icon : null
  if (card.kind === 'whiteboard') return <BoardIcon icon={icon} className={className} />
  return (
    <PageIcon
      kind={card.kind === 'database' ? 'database' : 'doc'}
      icon={icon}
      className={className}
    />
  )
}

/**
 * A card on the board, drawn by Excalidraw's extension point for embeds: the
 * canvas moves, resizes, rotates and binds it like any other element, and the
 * card only draws what the reader may see of its target. It takes no pointer
 * events of its own, so scrolling and pinching over it reach the canvas; only
 * its buttons do.
 */
export function CardView({
  target,
  height,
  zoom,
  selected,
}: {
  target: CardTarget
  height: number
  zoom: number
  selected: boolean
}) {
  const { t } = useTranslation('embeds')
  const value = useContext(CardsContext)
  const entry = value?.cards.get(target.id)
  const state = cardState(entry, value?.waiting ?? true)
  const titleOnly = zoom < TITLE_ONLY_ZOOM
  const frame = 'h-full w-full overflow-hidden select-none'

  if (state === 'restricted') {
    return <Restricted className={cn(frame, 'items-center')} />
  }
  if (state === 'removed' && entry) {
    return (
      <Removed
        className={cn(frame, '[&_button]:pointer-events-auto')}
        title={entry.title || t(`cards.untitled.${entry.kind}`)}
        restoring={value?.restoring === entry.id}
        onRestore={entry.can_restore ? () => value?.restore(entry) : undefined}
      />
    )
  }
  if (state === 'loading' || !entry) {
    return (
      <div
        aria-busy
        className={cn(frame, 'paper grid content-start gap-2.5 border border-border p-3.5')}
      >
        <span className="sr-only">{t('cards.loading')}</span>
        <Skeleton className="h-3 w-1/3" />
        <Skeleton className="h-4 w-3/4" />
        <Skeleton className="h-3 w-full" />
        <Skeleton className="h-3 w-2/3" />
      </div>
    )
  }

  const title = entry.title || t(`cards.untitled.${entry.kind}`)
  const place = [entry.project_name, ...entry.breadcrumbs.map((crumb) => crumb.title || '…')]
    .filter(Boolean)
    .join(' / ')
  const showOpen = selected || (value?.viewOnly ?? false)
  const titleStyle: CSSProperties = { fontSize: titleSize(zoom, height) }

  return (
    <div
      data-card={entry.kind}
      className={cn(
        frame,
        'paper relative flex flex-col border border-border text-left shadow-control',
        titleOnly ? 'justify-center px-4' : 'gap-1.5 px-3.5 pt-3 pb-3',
      )}
    >
      {titleOnly ? (
        <span
          className="line-clamp-2 font-semibold leading-tight tracking-tight text-fg"
          style={titleStyle}
        >
          {title}
        </span>
      ) : (
        <>
          <span className="flex min-w-0 items-center gap-1.5 pr-14 text-xs text-fg-subtle">
            <KindIcon card={entry} className="size-3.5 shrink-0 text-fg-subtle" />
            <span className="shrink-0">{t(`cards.kind.${entry.kind}`)}</span>
            {place ? (
              <>
                <span aria-hidden>·</span>
                <span className="min-w-0 truncate">{place}</span>
              </>
            ) : null}
          </span>
          <span
            className={cn(
              'line-clamp-2 font-semibold leading-snug text-fg',
              !entry.title && 'text-fg-muted',
            )}
            style={titleStyle}
          >
            {title}
          </span>
          {entry.excerpt ? (
            <span className="line-clamp-2 text-[13px] leading-snug text-fg-muted">
              {entry.excerpt}
            </span>
          ) : null}
          <span className="mt-auto flex min-w-0 items-center gap-2 pt-0.5">
            {entry.level_rank !== null && entry.level_rank !== undefined ? (
              <ItemLevel rank={entry.level_rank} plain className="text-[11px]" />
            ) : null}
          </span>
        </>
      )}
      {showOpen ? (
        <button
          type="button"
          onClick={() => value?.open(target)}
          onPointerDown={(event) => event.stopPropagation()}
          className="press pointer-events-auto absolute top-2 right-2 inline-flex h-6 cursor-pointer items-center gap-1 rounded-md border border-border bg-raised px-2 text-xs font-medium text-fg shadow-control anim-fade hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none"
          style={
            titleOnly
              ? { transform: `scale(${Math.min(1 / zoom, 3)})`, transformOrigin: 'top right' }
              : undefined
          }
        >
          {entry.kind === 'whiteboard' ? (
            <ArrowUpRight aria-hidden className="size-3.5" />
          ) : (
            <PanelRight aria-hidden className="size-3.5" />
          )}
          {t('cards.open')}
        </button>
      ) : null}
    </div>
  )
}

export { KindIcon }
