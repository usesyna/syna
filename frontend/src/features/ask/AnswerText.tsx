import { ArrowRight } from 'lucide-react'
import { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react'
import type { PointerEvent } from 'react'
import { useTranslation } from 'react-i18next'
import ReactMarkdown from 'react-markdown'
import type { Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { CITE_LINK_GAP, CitationPreview } from '@/components/ui/Citation'
import { iconSm, iconXs } from '@/components/ui/icon'
import {
  Popover,
  PopoverArrow,
  PopoverClose,
  PopoverContent,
  PopoverTrigger,
} from '@/components/ui/Popover'
import { sourceInfo, sourceVars } from '@/features/memories/describe'
import { ItemIcon, ItemLevel, useSourceName } from '@/features/memories/marks'
import { DerivedFrom, OutdatedMark, ScanMark, isOutdated } from '@/features/memories/summary'
import { cn } from '@/lib/cn'
import { originalOf, sourceTitle } from './answer'
import type { AskSource } from './api'
import { answerPlugin, settled } from './markdown'
import { useSourceDate, useSourceTargets } from './sourceLinks'

interface AnswerTextProps {
  text: string
  /** The sources by number, to name each citation. */
  sources: Map<number, AskSource>
  active: number | null
  onActive: (number: number | null) => void
  onOpen: (source: AskSource) => void
  /** A caret after the last word while the answer is written. */
  writing?: boolean
  className?: string
}

// The same marks as a chat message, dense enough to read many answers in a row.
const prose = cn(
  'text-md leading-relaxed text-fg break-words [overflow-wrap:anywhere]',
  '[&>*:first-child]:mt-0 [&_p]:mt-3 [&_ul]:mt-3 [&_ol]:mt-3 [&_pre]:mt-3 [&_blockquote]:mt-3 [&_table]:mt-3',
  '[&_ul]:list-disc [&_ol]:list-decimal [&_ul]:pl-5 [&_ol]:pl-5 [&_li]:mt-1.5 [&_li::marker]:text-fg-subtle [&_li_ul]:mt-1.5 [&_li_ol]:mt-1.5',
  '[&_strong]:font-semibold [&_del]:text-fg-muted',
  '[&_code]:rounded-xs [&_code]:bg-muted [&_code]:px-1 [&_code]:py-px [&_code]:font-mono [&_code]:text-[0.88em]',
  '[&_pre]:overflow-x-auto [&_pre]:rounded-sm [&_pre]:border [&_pre]:border-border [&_pre]:bg-subtle [&_pre]:px-3 [&_pre]:py-2 [&_pre]:text-sm [&_pre_code]:bg-transparent [&_pre_code]:p-0',
  '[&_blockquote]:border-l-2 [&_blockquote]:border-border-strong [&_blockquote]:pl-3 [&_blockquote]:text-fg-muted',
  '[&_h1,&_h2,&_h3,&_h4,&_h5,&_h6]:mt-5 [&_h1,&_h2,&_h3,&_h4,&_h5,&_h6]:font-display [&_h1,&_h2,&_h3,&_h4,&_h5,&_h6]:text-lg [&_h1,&_h2,&_h3,&_h4,&_h5,&_h6]:leading-snug [&_h1,&_h2,&_h3,&_h4,&_h5,&_h6]:font-semibold [&_h1,&_h2,&_h3,&_h4,&_h5,&_h6]:tracking-heading',
  '[&_table]:block [&_table]:overflow-x-auto [&_table]:text-sm [&_td]:border [&_td]:border-border [&_td]:px-2 [&_td]:py-1 [&_th]:border [&_th]:border-border [&_th]:bg-subtle [&_th]:px-2 [&_th]:py-1 [&_th]:text-left [&_th]:text-xs [&_th]:font-semibold [&_th]:text-fg-muted',
)

// What the citations of one answer need. Read from context, so that the components given to
// the Markdown renderer never change: new components would remount every chip, and a chip
// remounted under the pointer as it is hovered loses the click.
const CitationContext = createContext<{
  sources: Map<number, AskSource>
  active: number | null
  onActive: (number: number | null) => void
  onOpen: (source: AskSource) => void
} | null>(null)

function Citations({ numbers }: { numbers?: string }) {
  const citations = useContext(CitationContext)!
  return (
    // The word joiner keeps a citation on the line of the word it follows.
    <>
      {'⁠'}
      <span className="ml-1 space-x-0.5">
        {(numbers ?? '')
          .split(',')
          .map(Number)
          .map((number) => (
            <CitationChip
              key={number}
              number={number}
              source={citations.sources.get(number)}
              active={citations.active === number}
              onActive={citations.onActive}
              onOpen={citations.onOpen}
            />
          ))}
      </span>
    </>
  )
}

const components = {
  a: ({ children }) => <>{children}</>,
  img: () => null,
  cite: Citations,
  caret: () => <Caret />,
} as Components

/**
 * The answer, typeset for reading, with its citations as small numbered chips. Markdown
 * only: raw HTML is dropped, images are not drawn and a link written in the text shows as its words.
 */
export function AnswerText({
  text,
  sources,
  active,
  onActive,
  onOpen,
  writing = false,
  className,
}: AnswerTextProps) {
  const shown = writing ? settled(text) : text
  const plugins = useMemo(() => [remarkGfm, answerPlugin({ caret: writing })], [writing])

  return (
    <CitationContext value={{ sources, active, onActive, onOpen }}>
      <div className={cn(prose, className)}>
        {shown.trim() ? (
          <ReactMarkdown remarkPlugins={plugins} components={components} skipHtml>
            {shown}
          </ReactMarkdown>
        ) : writing ? (
          <p>
            <Caret />
          </p>
        ) : null}
      </div>
    </CitationContext>
  )
}

function Caret() {
  return (
    <span
      aria-hidden
      className="ml-0.5 inline-block h-[1em] w-0.5 translate-y-[0.15em] rounded-full bg-secondary motion-safe:animate-pulse"
    />
  )
}

function CitationChip({
  number,
  source,
  active,
  onActive,
  onOpen,
}: {
  number: number
  source: AskSource | undefined
  active: boolean
  onActive: (number: number | null) => void
  onOpen: (source: AskSource) => void
}) {
  const { t } = useTranslation('ask')
  const available = source?.state === 'available' ? source : undefined
  const title = available ? sourceTitle(available) : ''
  const label = title ? t('cite.label', { number, title }) : t('cite.labelUntitled', { number })
  const [mode, setMode] = useState<'hover' | 'pinned' | null>(null)
  const timer = useRef<number>(undefined)
  const chipRef = useRef<HTMLButtonElement>(null)
  const contentRef = useRef<HTMLDivElement>(null)
  const restoreFocus = useRef(false)

  useEffect(() => () => window.clearTimeout(timer.current), [])

  const changeOpen = (open: boolean) => {
    window.clearTimeout(timer.current)
    if (open) restoreFocus.current = true
    setMode(open ? 'pinned' : null)
  }

  const enterChip = (event: PointerEvent) => {
    if (event.pointerType === 'touch' || !window.matchMedia('(any-pointer: fine)').matches) return
    window.clearTimeout(timer.current)
    if (!mode) {
      timer.current = window.setTimeout(() => {
        restoreFocus.current = false
        setMode('hover')
      }, 250)
    }
  }
  const leave = () => {
    window.clearTimeout(timer.current)
    if (mode === 'hover') {
      timer.current = window.setTimeout(() => {
        if (!contentRef.current?.contains(document.activeElement)) setMode(null)
      }, 150)
    }
  }

  const chip = (
    <button
      ref={chipRef}
      type="button"
      aria-label={label}
      data-active={active || undefined}
      onMouseEnter={() => onActive(number)}
      onMouseLeave={() => onActive(null)}
      onFocus={() => onActive(number)}
      onBlur={() => onActive(null)}
      onPointerEnter={available ? enterChip : undefined}
      onPointerLeave={available ? leave : undefined}
      onClick={(event) => {
        if (mode !== 'hover') return
        // Keep the preview open when a click follows a hover.
        event.preventDefault()
        changeOpen(true)
        contentRef.current?.focus({ preventScroll: true })
      }}
      className={cn(
        'inline-grid h-4.5 min-w-4.5 cursor-pointer place-items-center rounded-xs px-1 align-[0.14em] font-text text-2xs leading-none font-bold tabular-nums',
        'transition-colors duration-(--duration-fast) ease-out',
        'focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-focus',
        active || (available && mode)
          ? 'bg-secondary-soft text-secondary-text'
          : 'bg-muted text-fg-muted',
      )}
    >
      {number}
    </button>
  )

  if (!available) return chip

  return (
    <Popover open={mode !== null} onOpenChange={changeOpen}>
      <PopoverTrigger asChild>{chip}</PopoverTrigger>
      <PopoverContent
        ref={contentRef}
        aria-label={label}
        sideOffset={0}
        alignOffset={-14}
        className="w-fit max-w-(--radix-popover-content-available-width) p-0"
        onPointerEnter={() => window.clearTimeout(timer.current)}
        onPointerLeave={leave}
        onOpenAutoFocus={(event) => {
          if (mode === 'hover') event.preventDefault()
        }}
        onCloseAutoFocus={(event) => {
          if (!restoreFocus.current) {
            event.preventDefault()
          } else if (document.activeElement === document.body) {
            chipRef.current?.focus({ preventScroll: true })
          }
        }}
        onEscapeKeyDown={(event) => {
          event.preventDefault()
          event.stopPropagation()
          restoreFocus.current = false
          changeOpen(false)
          chipRef.current?.focus({ preventScroll: true })
        }}
      >
        <SourcePreview source={available} onOpen={onOpen} />
      </PopoverContent>
    </Popover>
  )
}

function SourcePreview({
  source,
  onOpen,
}: {
  source: AskSource
  onOpen: (source: AskSource) => void
}) {
  const { t } = useTranslation('ask')
  const dateOf = useSourceDate()
  const { place, target, isPersonal } = useSourceTargets()
  const sourceName = useSourceName()
  const sourceType = source.source_type ?? ''
  const kind =
    source.kind === 'fact'
      ? t('sources.fact')
      : source.kind === 'page'
        ? t('sources.page')
        : sourceName(sourceType)

  return (
    <>
      <CitationPreview
        embedded
        className="max-h-(--radix-popover-content-available-height) overflow-y-auto [overflow-wrap:anywhere]"
        memory={{
          source: sourceInfo(sourceType).hue,
          title: sourceTitle(source) || t('sources.untitled'),
          origin: place(source) ?? '',
          kind,
          excerpt: source.excerpt?.trim() ?? '',
          footnote: dateOf(source) ?? undefined,
        }}
        icon={<ItemIcon item={source} className={cn(iconSm, 'shrink-0')} />}
        notice={
          isOutdated(source) || source.derived_from?.length || source.from_scan ? (
            <>
              <OutdatedMark item={source} unverified />
              {source.from_scan ? <ScanMark /> : null}
              <DerivedFrom
                sources={source.derived_from}
                link={(derived, title) => {
                  const original = originalOf(source, derived)
                  return target(original).kind !== 'none' ? (
                    <PopoverClose
                      type="button"
                      onClick={() => onOpen(original)}
                      className="max-w-48 cursor-pointer truncate rounded-xs font-medium text-secondary-text hover:underline focus-visible:shadow-focus focus-visible:outline-none"
                    >
                      {title}
                    </PopoverClose>
                  ) : (
                    <span className="max-w-48 truncate">{title}</span>
                  )
                }}
              />
            </>
          ) : null
        }
        badge={
          source.level_rank != null && source.workspace_id && !isPersonal(source) ? (
            <ItemLevel workspaceId={source.workspace_id} rank={source.level_rank} />
          ) : null
        }
        action={
          target(source).kind !== 'none' ? (
            <PopoverClose
              type="button"
              onClick={() => onOpen(source)}
              className="inline-flex cursor-pointer items-center gap-0.5 rounded-xs font-semibold text-secondary-text underline-offset-2 hover:underline focus-visible:shadow-focus focus-visible:outline-none"
            >
              {t('cite.open')}
              <ArrowRight aria-hidden className={iconXs} />
            </PopoverClose>
          ) : null
        }
      />
      <PopoverArrow asChild>
        <span
          aria-hidden
          style={{ height: CITE_LINK_GAP }}
          className={cn(
            sourceVars(sourceType),
            'pointer-events-none relative w-1.75',
            'before:absolute before:inset-y-0 before:left-1/2 before:border-l before:border-(--source)',
            'after:absolute after:inset-x-0 after:top-0 after:size-1.75 after:rounded-full after:bg-(--source) after:shadow-[0_0_0_2px_var(--color-raised)]',
          )}
        />
      </PopoverArrow>
    </>
  )
}
