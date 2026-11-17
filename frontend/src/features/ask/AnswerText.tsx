import { Fragment } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { blocks, sourceTitle } from './answer'
import type { Block, Segment } from './answer'
import type { AskSource } from './api'

interface AnswerTextProps {
  text: string
  turnKey: string
  /** The sources by number, to name each citation. */
  sources: Map<number, AskSource>
  active: number | null
  onActive: (number: number | null) => void
  onOpen: (source: AskSource) => void
  /** A caret after the last word while the answer is written. */
  writing?: boolean
  className?: string
}

/** The answer, typeset for reading, with its citations as small numbered chips. */
export function AnswerText({
  text,
  turnKey,
  sources,
  active,
  onActive,
  onOpen,
  writing = false,
  className,
}: AnswerTextProps) {
  const parsed = blocks(text)
  const groups: Block[][] = []
  for (const block of parsed) {
    const last = groups.at(-1)
    if (last && block.kind !== 'paragraph' && last[0]?.kind === block.kind) last.push(block)
    else groups.push([block])
  }

  const chips = (cite: number[]) => (
    <span className="ml-1 space-x-0.5">
      {cite.map((number) => (
        <CitationChip
          key={number}
          number={number}
          turnKey={turnKey}
          source={sources.get(number)}
          active={active === number}
          onActive={onActive}
          onOpen={onOpen}
        />
      ))}
    </span>
  )

  // A citation stays on the line of the word it follows: never alone at the start of a line.
  const render = (segments: Segment[], isLast: boolean): ReactNode => (
    <>
      {segments.map((segment, index) => {
        if ('cite' in segment) {
          return 'text' in (segments[index - 1] ?? {}) ? null : (
            <Fragment key={index}>{chips(segment.cite)}</Fragment>
          )
        }
        const next = segments[index + 1]
        if (!next || !('cite' in next)) return <Fragment key={index}>{segment.text}</Fragment>
        const found = segment.text.search(/\S+$/)
        const cut = found === -1 ? segment.text.length : found
        return (
          <Fragment key={index}>
            {segment.text.slice(0, cut)}
            <span className="whitespace-nowrap">
              {segment.text.slice(cut)}
              {chips(next.cite)}
            </span>
          </Fragment>
        )
      })}
      {isLast && writing ? <Caret /> : null}
    </>
  )

  return (
    <div className={cn('grid gap-3 text-lg leading-relaxed text-fg', className)}>
      {groups.map((group, groupIndex) => {
        const lastGroup = groupIndex === groups.length - 1
        const first = group[0]!
        if (first.kind === 'paragraph') {
          return (
            <p key={groupIndex} className="whitespace-pre-line">
              {render(first.segments, lastGroup)}
            </p>
          )
        }
        const List = first.kind === 'number' ? 'ol' : 'ul'
        return (
          <List
            key={groupIndex}
            className={cn(
              'grid gap-1.5 pl-5',
              first.kind === 'number' ? 'list-decimal' : 'list-disc marker:text-fg-subtle',
            )}
          >
            {group.map((block, index) => (
              <li key={index}>{render(block.segments, lastGroup && index === group.length - 1)}</li>
            ))}
          </List>
        )
      })}
      {groups.length === 0 && writing ? (
        <p>
          <Caret />
        </p>
      ) : null}
    </div>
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
  turnKey,
  source,
  active,
  onActive,
  onOpen,
}: {
  number: number
  turnKey: string
  source: AskSource | undefined
  active: boolean
  onActive: (number: number | null) => void
  onOpen: (source: AskSource) => void
}) {
  const { t } = useTranslation('ask')
  const title = source ? sourceTitle(source) : ''
  const label = title ? t('cite.label', { number, title }) : t('cite.labelUntitled', { number })
  return (
    <button
      type="button"
      aria-label={label}
      aria-controls={`${turnKey}-source-${number}`}
      data-active={active || undefined}
      onMouseEnter={() => onActive(number)}
      onMouseLeave={() => onActive(null)}
      onFocus={() => onActive(number)}
      onBlur={() => onActive(null)}
      onClick={() => {
        if (source) onOpen(source)
      }}
      className={cn(
        'inline-grid h-4.5 min-w-4.5 cursor-pointer place-items-center rounded-xs px-1 align-[0.14em] font-text text-2xs leading-none font-bold tabular-nums',
        'transition-colors duration-(--duration-fast) ease-out',
        'focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-focus',
        active ? 'bg-secondary-soft text-secondary-text' : 'bg-muted text-fg-muted',
      )}
    >
      {number}
    </button>
  )
}
