import { createContext, useContext, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import ReactMarkdown from 'react-markdown'
import type { Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { cn } from '@/lib/cn'
import { sourceTitle } from './answer'
import type { AskSource } from './api'
import { answerPlugin, settled } from './markdown'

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
  turnKey: string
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
              turnKey={citations.turnKey}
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
  turnKey,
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
    <CitationContext value={{ turnKey, sources, active, onActive, onOpen }}>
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
