import { ArrowUpRight, Shield, Trash2 } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { HoverCard } from 'radix-ui'
import type { ComponentProps, CSSProperties, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { AutoExtractedBadge, LevelBadge } from './Badge'
import type { Level } from './Badge'
import { iconSm, iconXs } from './icon'
import { SOURCE_STYLES } from './sources'
import type { SourceKind } from './sources'

/** Gap between an open citation and its preview, bridged by the connector. */
export const CITE_LINK_GAP = 12

const chipBase = cn(
  'relative mx-0.5 inline-flex h-[1.45em] items-center gap-1.25 rounded-sm border pr-1.75 pl-1.25 align-[0.06em] text-[0.875em] leading-none whitespace-nowrap',
  '[&>svg]:size-3.25 [&>svg]:stroke-[1.9]',
)

/** An @-mention of a person or page in text: pine on its soft tint, never a pill. */
export const mentionClasses = cn(
  'rounded-xs bg-secondary-soft px-1 pt-px pb-0.5 font-medium whitespace-nowrap text-secondary-text',
  'transition-colors duration-(--duration-fast) ease-out hover:bg-[color-mix(in_srgb,var(--color-secondary-soft)_80%,var(--color-secondary-text))]',
)

interface CitationChipProps extends Omit<ComponentProps<'a'>, 'title'> {
  source: SourceKind
  /** The short handle of the memory: an issue key, a PR number, a file name. */
  citeKey: string
  title?: string
  /** In place of the glyph of the source, such as the one of a fact or a page. */
  icon?: LucideIcon
  /** Drawn in place of any icon: the emoji a person gave the page. */
  glyph?: ReactNode
  /** Draws the open state with its connector, for a preview shown below. */
  open?: boolean
  /** Length of the connector in pixels when open. */
  linkLength?: number
}

/** A memory cited inline in page text. Reads as part of the sentence. */
export function CitationChip({
  source,
  citeKey,
  title,
  icon,
  glyph,
  open,
  linkLength,
  className,
  style,
  ...props
}: CitationChipProps) {
  const { icon: sourceIcon, vars } = SOURCE_STYLES[source]
  const Icon = icon ?? sourceIcon
  return (
    <a
      data-state={open ? 'open' : undefined}
      style={
        linkLength === undefined
          ? style
          : ({ ...style, '--cite-link': `${linkLength}px` } as CSSProperties)
      }
      className={cn(
        chipBase,
        vars,
        'cursor-pointer border-border-strong bg-subtle text-fg-muted',
        'transition-[background-color,border-color,box-shadow] duration-(--duration-fast) ease-out',
        'hover:border-secondary-text hover:bg-raised hover:shadow-control',
        'focus-visible:shadow-focus focus-visible:outline-none',
        'data-[state=open]:border-(--source) data-[state=open]:bg-(--source-soft)',
        // The connector: the one place the node motif carries meaning.
        'data-[state=open]:before:absolute data-[state=open]:before:top-full data-[state=open]:before:left-2.5 data-[state=open]:before:h-(--cite-link,12px) data-[state=open]:before:border-l-[1.5px] data-[state=open]:before:border-(--source)',
        'data-[state=open]:after:absolute data-[state=open]:after:top-[calc(100%+var(--cite-link,12px)-3px)] data-[state=open]:after:left-[7.25px] data-[state=open]:after:z-2 data-[state=open]:after:size-1.75 data-[state=open]:after:rounded-full data-[state=open]:after:bg-(--source) data-[state=open]:after:shadow-[0_0_0_2px_var(--color-raised)]',
        className,
      )}
      {...props}
    >
      {glyph ?? <Icon aria-hidden className="text-(--source)" />}
      <span className="font-semibold text-fg">{citeKey}</span>
      {title ? <span className="max-w-[26ch] truncate">{title}</span> : null}
    </a>
  )
}

/**
 * A citation the reader is not cleared to open, or one whose memory was removed.
 * Says so without revealing what it is, unless a `label` says what the reader may know.
 */
export function CitationUnavailable({
  removed = false,
  label,
  className,
  ...props
}: Omit<ComponentProps<'span'>, 'children'> & {
  removed?: boolean
  label?: string
}) {
  const { t } = useTranslation()
  return (
    <span
      className={cn(
        chipBase,
        'cursor-default border-dashed border-border bg-transparent text-fg-subtle',
        className,
      )}
      {...props}
    >
      {removed ? <Trash2 aria-hidden /> : <Shield aria-hidden />}
      <span className="font-medium">
        {label ?? (removed ? t('citation.removed') : t('citation.noAccess'))}
      </span>
    </span>
  )
}

export interface CitationMemory {
  source: SourceKind
  citeKey: string
  title: string
  /** Where it lives in the source, for example "acme/atlas". */
  origin: string
  /** What it is there, for example "Pull request #213". */
  kind: string
  excerpt: string
  /** A dated fact about it, for example "Merged Oct 21, 2026". */
  footnote?: string
  level: Level
  autoExtracted?: boolean
  /** Link to the original in its source. */
  url?: string
}

interface CitationPreviewProps {
  memory: Omit<CitationMemory, 'citeKey' | 'level'> & Partial<Pick<CitationMemory, 'level'>>
  icon?: ReactNode
  badge?: ReactNode
  action?: ReactNode
  /** Said under the excerpt, for example that it may be outdated. */
  notice?: ReactNode
  embedded?: boolean
  className?: string
}

/** Enough to trust a claim without leaving the page. */
export function CitationPreview({
  memory,
  icon,
  badge,
  action,
  notice,
  embedded = false,
  className,
}: CitationPreviewProps) {
  const { t } = useTranslation()
  const { icon: Icon, vars } = SOURCE_STYLES[memory.source]
  const level = badge ?? (memory.level ? <LevelBadge level={memory.level} /> : null)
  return (
    <div
      role="group"
      aria-label={t('citation.preview')}
      className={cn(
        vars,
        'w-102 max-w-full rounded-lg text-sm leading-normal text-fg',
        !embedded && 'glass',
        className,
      )}
    >
      <div className="px-3.5 pt-3 pb-3.5">
        <div className="flex items-center gap-1.5 text-xs text-fg-subtle">
          {icon ?? <Icon aria-hidden className={cn(iconSm, 'text-(--source)')} />}
          {memory.origin ? (
            <>
              <span className="truncate">{memory.origin}</span>
              <DotSeparator />
            </>
          ) : null}
          <span className="truncate">{memory.kind}</span>
          {memory.url ? (
            <a
              href={memory.url}
              target="_blank"
              rel="noreferrer"
              className="ml-auto inline-flex shrink-0 items-center gap-0.75 font-semibold text-secondary-text underline-offset-2 hover:underline"
            >
              {t('citation.openIn', { source: t(`sources.${memory.source}`) })}
              <ArrowUpRight aria-hidden className={iconXs} />
            </a>
          ) : null}
        </div>
        <div className="mt-1.5 font-display text-lg leading-snug font-semibold tracking-heading">
          {memory.title}
        </div>
        {memory.excerpt ? <p className="mt-1 text-fg-muted">{memory.excerpt}</p> : null}
        {notice ? <div className="mt-2 grid gap-1">{notice}</div> : null}
      </div>
      {memory.footnote || memory.autoExtracted || level || action ? (
        <div className="flex flex-wrap items-center gap-2 border-t border-glass-divider px-3.5 py-2 text-xs text-fg-subtle">
          {memory.footnote ? <span>{memory.footnote}</span> : null}
          <span className="flex-1" />
          {memory.autoExtracted ? <AutoExtractedBadge /> : null}
          {level}
          {action}
        </div>
      ) : null}
    </div>
  )
}

export function DotSeparator({ className }: { className?: string }) {
  return (
    <span
      aria-hidden
      className={cn('inline-block size-0.5 shrink-0 rounded-full bg-current opacity-70', className)}
    />
  )
}

interface CitationProps extends Omit<CitationChipProps, 'source' | 'citeKey' | 'title' | 'open'> {
  memory: CitationMemory
  open?: boolean
  defaultOpen?: boolean
  onOpenChange?: (open: boolean) => void
  children?: ReactNode
}

/** A citation chip that previews its memory on hover or keyboard focus. */
export function Citation({ memory, open, defaultOpen, onOpenChange, ...props }: CitationProps) {
  return (
    <HoverCard.Root
      open={open}
      defaultOpen={defaultOpen}
      onOpenChange={onOpenChange}
      openDelay={250}
      closeDelay={150}
    >
      <HoverCard.Trigger asChild>
        <CitationChip
          source={memory.source}
          citeKey={memory.citeKey}
          title={memory.title}
          linkLength={CITE_LINK_GAP}
          {...props}
        />
      </HoverCard.Trigger>
      <HoverCard.Portal>
        <HoverCard.Content
          side="bottom"
          align="start"
          alignOffset={-14}
          sideOffset={CITE_LINK_GAP}
          collisionPadding={8}
          className="z-(--z-float) origin-(--radix-hover-card-content-transform-origin) data-[state=closed]:anim-exit data-[state=open]:anim-pop"
        >
          <CitationPreview memory={memory} />
        </HoverCard.Content>
      </HoverCard.Portal>
    </HoverCard.Root>
  )
}
