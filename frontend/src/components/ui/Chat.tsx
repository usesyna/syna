import { ArrowUp, AtSign, Copy, Paperclip, RefreshCw, ThumbsUp } from 'lucide-react'
import { useId, useState } from 'react'
import type { ComponentProps, FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { LevelBadge } from './Badge'
import type { Level } from './Badge'
import { IconButton } from './Button'
import { DotSeparator } from './Citation'
import { iconSm, iconXs } from './icon'
import { SOURCE_STYLES } from './sources'
import type { SourceKind } from './sources'

/** What the person asked, on a quiet fill so the answer stays the loudest thing. */
export function UserMessage({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div
      className={cn(
        'max-w-[88%] self-end rounded-md bg-muted px-3 py-2 leading-snug font-medium',
        className,
      )}
    >
      {children}
    </div>
  )
}

interface AssistantMessageProps {
  author: ReactNode
  children: ReactNode
  /** How the answer was found, for example "Read 14 memories across 2 sources". */
  trail?: ReactNode
  /** Sources list placed under the answer. */
  sources?: ReactNode
  onCopy?: () => void
  onHelpful?: () => void
  onRegenerate?: () => void
  className?: string
}

export function AssistantMessage({
  author,
  children,
  trail,
  sources,
  onCopy,
  onHelpful,
  onRegenerate,
  className,
}: AssistantMessageProps) {
  const { t } = useTranslation()
  return (
    <div className={className}>
      <div className="flex h-6 items-center gap-1.5 font-display text-md font-semibold">
        {author}
        <span className="-mr-1.5 ml-auto flex gap-0.5 text-fg-subtle">
          <IconButton
            size="xs"
            label={t('chat.copy')}
            icon={<Copy aria-hidden className={iconSm} />}
            onClick={onCopy}
          />
          <IconButton
            size="xs"
            label={t('chat.helpful')}
            icon={<ThumbsUp aria-hidden className={iconSm} />}
            onClick={onHelpful}
          />
          <IconButton
            size="xs"
            label={t('chat.regenerate')}
            icon={<RefreshCw aria-hidden className={iconSm} />}
            onClick={onRegenerate}
          />
        </span>
      </div>
      <div className="mt-1 leading-[1.6]">{children}</div>
      {trail ? (
        <p className="mt-2 flex items-center gap-1.5 text-xs text-fg-subtle [&>svg]:size-3 [&>svg]:stroke-[1.9]">
          {trail}
        </p>
      ) : null}
      {sources}
    </div>
  )
}

interface CitationRefProps extends ComponentProps<'a'> {
  index: number
}

/** A numbered reference to the source list under an answer. */
export function CitationRef({ index, className, ...props }: CitationRefProps) {
  const { t } = useTranslation()
  return (
    <a
      aria-label={t('chat.sourceRef', { index })}
      className={cn(
        'inline-grid h-4 min-w-4 cursor-pointer place-items-center rounded-xs bg-muted px-0.75 align-[0.12em] text-2xs leading-none font-bold text-fg-muted tabular-nums',
        'hover:bg-secondary-soft hover:text-secondary-text',
        className,
      )}
      {...props}
    >
      {index}
    </a>
  )
}

interface SourceListProps {
  count: number
  children: ReactNode
  className?: string
}

export function SourceList({ count, children, className }: SourceListProps) {
  const { t } = useTranslation()
  return (
    <div className={cn('mt-4 border-t border-border pt-3', className)}>
      <div className="flex items-baseline justify-between text-xs font-semibold text-fg-subtle">
        {t('chat.sources')}
        <span className="font-regular">{t('chat.cited', { count })}</span>
      </div>
      <div className="mt-1 grid gap-px">{children}</div>
    </div>
  )
}

interface SourceItemProps extends Omit<ComponentProps<'a'>, 'title'> {
  index: number
  source: SourceKind
  citeKey: string
  title: string
  /** Already formatted, for example "Oct 14". */
  date: string
  level: Level
}

export function SourceItem({
  index,
  source,
  citeKey,
  title,
  date,
  level,
  className,
  ...props
}: SourceItemProps) {
  const { t } = useTranslation()
  const { icon: Icon, vars } = SOURCE_STYLES[source]
  return (
    <a
      className={cn(
        vars,
        '-mx-1.5 grid grid-cols-[16px_minmax(0,1fr)] items-start gap-x-2 rounded-sm px-1.5 py-2 text-sm leading-snug',
        'transition-colors duration-(--duration-fast) ease-out hover:bg-muted',
        className,
      )}
      {...props}
    >
      <span
        aria-hidden
        className="mt-px inline-grid h-4 min-w-4 place-items-center rounded-xs bg-muted px-0.75 text-2xs leading-none font-bold text-fg-muted tabular-nums"
      >
        {index}
      </span>
      <span className="truncate font-semibold">
        {citeKey} <span className="font-regular text-fg-muted">{title}</span>
      </span>
      <span className="col-start-2 mt-0.5 flex items-center gap-1.5 text-xs text-fg-subtle">
        <Icon aria-hidden className={cn(iconXs, 'text-(--source)')} />
        {t(`sources.${source}`)}
        <DotSeparator />
        {date}
        <DotSeparator />
        <LevelBadge level={level} plain />
      </span>
    </a>
  )
}

interface ComposerProps {
  placeholder: string
  onSubmit: (text: string) => void
  onAttach?: () => void
  onMention?: () => void
  defaultValue?: string
  className?: string
}

/** Where a question is written. Send is the only coral button and waits for text. */
export function Composer({
  placeholder,
  onSubmit,
  onAttach,
  onMention,
  defaultValue = '',
  className,
}: ComposerProps) {
  const { t } = useTranslation()
  const id = useId()
  const [text, setText] = useState(defaultValue)
  const empty = text.trim() === ''

  function submit(event?: FormEvent) {
    event?.preventDefault()
    if (empty) return
    onSubmit(text.trim())
    setText('')
  }

  return (
    <form
      onSubmit={submit}
      className={cn(
        'rounded-md border border-border-control bg-surface',
        'transition-[border-color,box-shadow] duration-(--duration-fast) ease-out',
        'focus-within:border-focus focus-within:ring-3 focus-within:ring-focus-soft',
        className,
      )}
    >
      <label htmlFor={id} className="sr-only">
        {placeholder}
      </label>
      <textarea
        id={id}
        rows={2}
        value={text}
        placeholder={placeholder}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault()
            submit()
          }
        }}
        className="block min-h-13 w-full resize-none bg-transparent px-3 pt-2.5 text-md leading-normal caret-accent outline-none placeholder:text-fg-subtle"
      />
      <div className="flex items-center gap-0.5 p-1.5">
        <IconButton label={t('chat.attach')} icon={<Paperclip aria-hidden />} onClick={onAttach} />
        <IconButton label={t('chat.mention')} icon={<AtSign aria-hidden />} onClick={onMention} />
        <IconButton
          type="submit"
          variant="accent"
          label={t('chat.send')}
          icon={<ArrowUp aria-hidden />}
          disabled={empty}
          className="ml-auto"
        />
      </div>
    </form>
  )
}
