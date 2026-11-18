import {
  ArrowUp,
  ChevronDown,
  FolderClosed,
  Globe,
  Layers,
  ListChecks,
  Lock,
  Square,
} from 'lucide-react'
import { useEffect, useLayoutEffect, useState } from 'react'
import type { ReactNode, RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import type { Project } from '@/api/hooks'
import { Chip } from '@/components/ui/Badge'
import { IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { Tooltip } from '@/components/ui/Tooltip'
import { iconSm, iconXs } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import type { Scope } from './scope'
import type { AskNotice } from './useLiveAnswer'

interface ComposerProps {
  inputRef: RefObject<HTMLTextAreaElement | null>
  value: string
  onChange: (value: string) => void
  onSubmit: () => void
  onStop: () => void
  /** An answer is being written: Send becomes Stop. */
  busy: boolean
  /** Up in an empty composer brings the last question back, to edit it. */
  onEditLast?: () => void
  scope: ReactNode
  sourcesOnly: boolean
  onSourcesOnly: (value: boolean) => void
  notice: AskNotice | null
  onNoticeDone: () => void
  placeholder: string
}

/** Where questions are written. Ready to type as soon as the screen opens. */
export function Composer({
  inputRef,
  value,
  onChange,
  onSubmit,
  onStop,
  busy,
  onEditLast,
  scope,
  sourcesOnly,
  onSourcesOnly,
  notice,
  onNoticeDone,
  placeholder,
}: ComposerProps) {
  const { t } = useTranslation('ask')
  const waiting = useRateWait(notice, onNoticeDone)
  const blocked = waiting !== null
  const empty = value.trim() === ''
  // Not controlled: React rewrites a controlled textarea's text at every key, and the browser's
  // undo then takes the question back one letter at a time. The text is written when it differs.
  useLayoutEffect(() => {
    const element = inputRef.current
    if (element && element.value !== value) element.value = value
  }, [inputRef, value])

  return (
    <div>
      {notice ? (
        <p
          role="alert"
          className="glass mb-2 flex items-start gap-2 rounded-lg px-3 py-2 text-sm text-warning-text"
        >
          {notice.kind === 'rate'
            ? t('rate.body', { time: formatWait(waiting ?? 0, t) })
            : errorMessage(notice.error)}
        </p>
      ) : null}
      {/* A floating glass bar: the thread scrolls under it. */}
      <form
        onSubmit={(event) => {
          event.preventDefault()
          if (!busy && !empty && !blocked) onSubmit()
        }}
        className={cn(
          'glass rounded-xl p-1.5',
          'transition-[border-color] duration-(--duration-fast) ease-out focus-within:border-focus',
        )}
      >
        <label htmlFor="ask-question" className="sr-only">
          {t('composer.label')}
        </label>
        <textarea
          id="ask-question"
          ref={inputRef}
          rows={1}
          autoFocus
          placeholder={placeholder}
          aria-describedby="ask-composer-help"
          maxLength={2000}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.nativeEvent.isComposing) return
            if (event.key === 'Enter' && !event.shiftKey) {
              event.preventDefault()
              event.currentTarget.form?.requestSubmit()
            } else if (event.key === 'ArrowUp' && value === '' && onEditLast) {
              event.preventDefault()
              onEditLast()
            } else if (event.key === 'Escape' && busy) {
              event.preventDefault()
              onStop()
            }
          }}
          className="block max-h-60 min-h-11 w-full resize-none bg-transparent px-2.5 pt-2.5 text-md leading-normal outline-none field-sizing-content placeholder:text-fg-subtle"
        />
        <div className="flex items-center gap-1.5 pt-1">
          {scope}
          <Tooltip content={t('composer.sourcesOnlyHelp')}>
            <Chip
              pressed={sourcesOnly}
              onClick={() => {
                onSourcesOnly(!sourcesOnly)
                inputRef.current?.focus()
              }}
              aria-describedby="ask-composer-help"
            >
              <ListChecks aria-hidden className={iconXs} />
              {t('composer.sourcesOnly')}
            </Chip>
          </Tooltip>
          <p
            id="ask-composer-help"
            className="ml-auto min-w-0 truncate px-1 text-xs text-fg-subtle max-md:sr-only"
          >
            {sourcesOnly ? t('composer.sourcesOnlyOn') : t('composer.honest')}
            <span className="sr-only">
              {' '}
              ↵ {t('composer.keySend')}, ⇧↵ {t('composer.keyNewline')}
              {onEditLast ? `, ↑ ${t('composer.keyEdit')}` : null}
            </span>
          </p>
          {busy ? (
            // Quiet on purpose: the answer is what matters while it is written.
            <Tooltip content={t('composer.stop')} shortcut="esc">
              <button
                type="button"
                aria-label={t('composer.stop')}
                onClick={onStop}
                className="press inline-flex h-(--control-sm) shrink-0 cursor-pointer items-center gap-1.5 rounded-sm px-2 text-xs font-medium text-fg-muted transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover hover:text-fg focus-visible:shadow-focus focus-visible:outline-none max-md:ml-auto"
              >
                <Square aria-hidden className="size-2.5 fill-current" />
                {t('composer.stopShort')}
              </button>
            </Tooltip>
          ) : (
            <IconButton
              type="submit"
              variant="accent"
              label={t('composer.send')}
              shortcut="↵"
              icon={<ArrowUp aria-hidden />}
              disabled={empty || blocked}
              className="shrink-0 max-md:ml-auto"
            />
          )}
        </div>
      </form>
    </div>
  )
}

/** Seconds left before asking again after a rate limit; null when there is no wait. */
function useRateWait(notice: AskNotice | null, onDone: () => void): number | null {
  const until = notice?.kind === 'rate' ? notice.until : null
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (until === null) return
    const timer = window.setInterval(() => {
      const current = Date.now()
      setNow(current)
      if (current >= until) onDone()
    }, 1000)
    return () => window.clearInterval(timer)
  }, [until, onDone])
  if (until === null) return null
  return Math.max(1, Math.ceil((until - now) / 1000))
}

function formatWait(
  seconds: number,
  t: (key: 'rate.seconds' | 'rate.minutes', options: { count: number }) => string,
) {
  return seconds < 60
    ? t('rate.seconds', { count: seconds })
    : t('rate.minutes', { count: Math.ceil(seconds / 60) })
}

interface ScopeMenuProps {
  scope: Scope
  onChange: (scope: Scope) => void
  workspaceName: string
  projects: Project[]
  /** In a conversation the scope is fixed. */
  locked: boolean
}

export function ScopeMenu({ scope, onChange, workspaceName, projects, locked }: ScopeMenuProps) {
  const { t } = useTranslation('ask')
  const name =
    scope.kind === 'all'
      ? t('scope.all')
      : scope.kind === 'project'
        ? scope.project.name
        : workspaceName
  const icon =
    scope.kind === 'all' ? (
      <Globe aria-hidden className={iconXs} />
    ) : scope.kind === 'project' ? (
      <FolderClosed aria-hidden className={iconXs} />
    ) : (
      <Layers aria-hidden className={iconXs} />
    )

  if (locked) {
    return (
      <Tooltip content={t('scope.locked')}>
        <span
          tabIndex={0}
          className="inline-flex h-6 max-w-56 items-center gap-1.5 rounded-sm px-2 text-xs font-medium text-fg-muted focus-visible:outline-2 focus-visible:outline-focus"
        >
          {icon}
          <span className="sr-only">{t('scope.label')}</span>
          <span className="truncate">{name}</span>
          <Lock aria-hidden className={cn(iconXs, 'text-fg-subtle')} />
        </span>
      </Tooltip>
    )
  }

  const value = scope.kind === 'project' ? `project:${scope.project.id}` : scope.kind
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Chip aria-label={t('scope.change', { name })} className="max-w-56">
          {icon}
          <span className="truncate">{name}</span>
          <ChevronDown aria-hidden className={cn(iconSm, '-mr-0.5 text-fg-subtle')} />
        </Chip>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-h-80 overflow-y-auto">
        <DropdownMenuLabel>{t('scope.label')}</DropdownMenuLabel>
        <DropdownMenuRadioGroup
          value={value}
          onValueChange={(next) => {
            if (next === 'all') onChange({ kind: 'all' })
            else if (next === 'workspace') onChange({ kind: 'workspace' })
            else {
              const project = projects.find((item) => `project:${item.id}` === next)
              if (project) onChange({ kind: 'project', project })
            }
          }}
        >
          <DropdownMenuRadioItem value="workspace" icon={<Layers aria-hidden />}>
            {t('scope.workspace', { name: workspaceName })}
          </DropdownMenuRadioItem>
          {projects.length > 1 ? (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuLabel>{t('scope.projects')}</DropdownMenuLabel>
              {projects.map((project) => (
                <DropdownMenuRadioItem
                  key={project.id}
                  value={`project:${project.id}`}
                  icon={<FolderClosed aria-hidden />}
                >
                  {project.name}
                </DropdownMenuRadioItem>
              ))}
            </>
          ) : null}
          <DropdownMenuSeparator />
          <DropdownMenuRadioItem value="all" icon={<Globe aria-hidden />}>
            {t('scope.all')}
          </DropdownMenuRadioItem>
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
