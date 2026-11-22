import { ArrowUp, Building2, ChevronDown, FolderClosed, Layers, Lock, Square } from 'lucide-react'
import { useEffect, useLayoutEffect, useState } from 'react'
import type { ReactNode, RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import type { Project } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Button, IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { Tooltip } from '@/components/ui/Tooltip'
import { iconSm, iconXs } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import type { AgentUnavailable } from './agentMode'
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
  saving?: boolean
  /** Up in an empty composer brings the last question back, to edit it. */
  onEditLast?: () => void
  scope: ReactNode
  scopeState?: 'loading' | 'unavailable'
  sourcesOnly: boolean
  onSourcesOnly: (value: boolean) => void
  notice: AskNotice | null
  onNoticeDone: () => void
  placeholder: string
  /** Keyboard hints under the field. */
  hints?: ReactNode
  /** Esc, while no answer is being written, moves the keyboard to the answers. */
  onLeave?: () => void
  /** Shows what answers use under the field; it is read to screen readers either way. */
  note?: boolean
  /** The agent mode switch; without it, the composer has none. */
  agent?: AgentControl
}

export interface AgentControl {
  on: boolean
  onChange: (on: boolean) => void
  /** Why agent mode cannot answer here, or null when it can. */
  unavailable: AgentUnavailable | null
  /** Says why above the field (a new question): the switch alone says it on hover. */
  explain: boolean
  /** For admins, where the chat model is set. */
  settingsHref?: string
}

/** Where questions are written. Ready to type as soon as the screen opens. */
export function Composer({
  inputRef,
  value,
  onChange,
  onSubmit,
  onStop,
  busy,
  saving,
  onEditLast,
  scope,
  scopeState,
  sourcesOnly,
  onSourcesOnly,
  notice,
  onNoticeDone,
  placeholder,
  hints,
  onLeave,
  note = true,
  agent,
}: ComposerProps) {
  const { t } = useTranslation('ask')
  const waiting = useRateWait(notice, onNoticeDone)
  const blocked = saving || waiting !== null || scopeState !== undefined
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
      {agent?.unavailable && agent.explain && !sourcesOnly ? (
        <AgentNotice reason={agent.unavailable} settingsHref={agent.settingsHref} />
      ) : null}
      {scopeState ? (
        <p
          id="ask-scope-status"
          role={scopeState === 'loading' ? 'status' : 'alert'}
          className={cn(
            'glass mb-2 rounded-lg px-3 py-2 text-sm',
            scopeState === 'loading' ? 'text-fg-muted' : 'text-warning-text',
          )}
        >
          {t(`scope.${scopeState}`)}
        </p>
      ) : null}
      <form
        onSubmit={(event) => {
          event.preventDefault()
          if (!busy && !empty && !blocked) onSubmit()
        }}
        className={cn(
          'glass rounded-lg p-1',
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
          aria-describedby={scopeState ? 'ask-scope-status ask-composer-help' : 'ask-composer-help'}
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
            } else if (event.key === 'Escape' && onLeave) {
              event.preventDefault()
              onLeave()
            }
          }}
          className="block max-h-[40dvh] min-h-(--control-md) w-full resize-none bg-transparent px-2 py-2 text-md leading-5 outline-none field-sizing-content placeholder:text-fg-subtle"
        />
        <div className="flex items-center gap-1">
          {scope}
          {agent ? (
            <AgentSwitch
              agent={agent}
              disabled={sourcesOnly}
              onDone={() => inputRef.current?.focus()}
            />
          ) : null}
          <Tooltip content={t('composer.sourcesOnlyHelp')}>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="shrink-0"
              aria-pressed={sourcesOnly}
              onClick={() => {
                onSourcesOnly(!sourcesOnly)
                inputRef.current?.focus()
              }}
            >
              {t('composer.sourcesOnly')}
            </Button>
          </Tooltip>
          <span className="flex-1" />
          {busy ? (
            // Neutral on purpose: coral is for asking, and the answer is what matters while it is written.
            <button
              type="button"
              aria-label={t('composer.stop')}
              onClick={onStop}
              className="press inline-flex h-(--control-sm) shrink-0 cursor-pointer items-center gap-1.5 rounded-sm bg-inverse pr-1 pl-2.5 text-sm font-semibold text-fg-inverse transition-opacity duration-(--duration-fast) ease-out hover:opacity-90 focus-visible:shadow-focus focus-visible:outline-none max-sm:pr-2.5"
            >
              <Square aria-hidden className="size-2.5 fill-current" />
              {t('composer.stopShort')}
              <Kbd tone="inverse" className="max-sm:hidden">
                esc
              </Kbd>
            </button>
          ) : (
            <IconButton
              type="submit"
              variant="accent"
              label={t('composer.send')}
              shortcut="↵"
              icon={<ArrowUp aria-hidden />}
              disabled={empty || blocked}
            />
          )}
        </div>
      </form>
      <div className="mt-2 flex flex-wrap items-center justify-center gap-x-4 gap-y-1 text-2xs text-fg-subtle max-md:sr-only">
        {/* Said once, on a new question; later it stays for screen readers only. */}
        <p id="ask-composer-help" className={note ? undefined : 'sr-only'}>
          {sourcesOnly ? t('composer.sourcesOnlyOn') : t('composer.honest')}
          <span className="sr-only">
            {' '}
            ↵ {t('composer.keySend')}, ⇧↵ {t('composer.keyNewline')}
            {onEditLast ? `, ↑ ${t('composer.keyEdit')}` : null}
            {onLeave ? `, esc ${t('composer.keyAnswers')}` : null}
          </span>
        </p>
        {hints}
      </div>
    </div>
  )
}

/**
 * Agent mode on or off: on, the assistant may use Syna's tools and propose changes; off, it
 * answers from what it finds. Off and disabled where agent mode cannot answer.
 */
function AgentSwitch({
  agent,
  disabled,
  onDone,
}: {
  agent: AgentControl
  disabled: boolean
  onDone: () => void
}) {
  const { t } = useTranslation('ask')
  const available = agent.unavailable === null
  const on = agent.on && available && !disabled
  return (
    <Tooltip content={available ? t('agent.help') : t(`agent.unavailable.${agent.unavailable!}`)}>
      <button
        type="button"
        role="switch"
        aria-checked={on}
        aria-disabled={!available || disabled || undefined}
        onClick={() => {
          if (!available || disabled) return
          agent.onChange(!agent.on)
          onDone()
        }}
        className={cn(
          'inline-flex h-(--control-sm) shrink-0 cursor-pointer items-center gap-1.5 rounded-sm px-2 text-sm font-semibold',
          'transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover focus-visible:shadow-focus focus-visible:outline-none',
          on ? 'text-secondary-text' : 'text-fg-subtle',
          'aria-disabled:cursor-not-allowed aria-disabled:hover:bg-transparent',
        )}
      >
        <span
          aria-hidden
          className={cn(
            'relative h-3 w-5 rounded-full transition-colors duration-(--duration-fast)',
            on ? 'bg-secondary' : 'bg-border-control',
          )}
        >
          <span
            className={cn(
              'absolute top-0.5 left-0.5 size-2 rounded-full bg-on-secondary transition-[translate] duration-(--duration-fast)',
              on && 'translate-x-2',
            )}
          />
        </span>
        {t('agent.label')}
      </button>
    </Tooltip>
  )
}

/** Why agent mode cannot answer here; for admins, where the chat model is changed. */
function AgentNotice({
  reason,
  settingsHref,
}: {
  reason: AgentUnavailable
  settingsHref?: string
}) {
  const { t } = useTranslation('ask')
  return (
    <p className="mb-2 px-1 text-center text-xs text-fg-subtle">
      {t(`agent.unavailable.${reason}`)}
      {reason === 'model' ? (
        settingsHref ? (
          <>
            {' '}
            <Link
              to={settingsHref}
              className="rounded-xs font-semibold text-secondary-text underline-offset-2 hover:underline focus-visible:shadow-focus focus-visible:outline-none"
            >
              {t('agent.settings')}
            </Link>
          </>
        ) : (
          ` ${t('agent.askAdmin')}`
        )
      ) : null}
    </p>
  )
}

/** One keyboard hint under the composer: its keys, then what they do. */
export function KeyHint({ keys, children }: { keys: ReactNode[]; children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1">
      {keys.map((key, index) => (typeof key === 'string' ? <Kbd key={index}>{key}</Kbd> : key))}
      <span className="ml-0.5">{children}</span>
    </span>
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
  workspaceIcon?: string | null
  projects: Project[]
  /** In a conversation the scope is fixed. */
  locked: boolean
  unresolved?: boolean
  /** The menu opened by its shortcut as well as by a click. */
  open?: boolean
  onOpenChange?: (open: boolean) => void
}

/** The id of the scope token, which its shortcut focuses when the scope is fixed. */
export const SCOPE_ID = 'ask-scope'

// The first token inside the composer: where the question is asked.
const tokenClasses = cn(
  'inline-flex h-(--control-sm) min-w-0 max-w-56 items-center gap-1.5 rounded-sm px-1.5 text-sm font-semibold text-fg',
  'bg-glass-hover shadow-[inset_0_0_0_1px_var(--glass-divider)] outline-none focus-visible:shadow-focus',
)

export function ScopeMenu({
  scope,
  onChange,
  workspaceName,
  workspaceIcon,
  projects,
  locked,
  unresolved,
  open,
  onOpenChange,
}: ScopeMenuProps) {
  const { t } = useTranslation('ask')
  const name = unresolved
    ? t('scope.projects')
    : scope.kind === 'all'
      ? t('scope.all')
      : scope.kind === 'project'
        ? scope.project.name
        : workspaceName
  const project =
    scope.kind === 'project' ? projects.find((item) => item.id === scope.project.id) : undefined
  const icon = unresolved ? (
    <FolderClosed aria-hidden className={cn(iconSm, 'shrink-0 text-fg-subtle')} />
  ) : scope.kind === 'all' ? (
    <Layers aria-hidden className={cn(iconSm, 'shrink-0 text-fg-subtle')} />
  ) : scope.kind === 'project' ? (
    <Avatar name={name} icon={project?.icon} shape="square" size="xs" decorative />
  ) : workspaceIcon ? (
    <Avatar name={workspaceName} icon={workspaceIcon} shape="square" size="xs" decorative />
  ) : (
    <Building2 aria-hidden className={cn(iconSm, 'shrink-0 text-fg-subtle')} />
  )

  if (locked) {
    return (
      <Tooltip content={t('scope.locked')}>
        <span id={SCOPE_ID} tabIndex={0} className={cn(tokenClasses, 'font-medium text-fg-muted')}>
          {icon}
          <span className="sr-only">{t('scope.label')}</span>
          <span className="truncate">{name}</span>
          <Lock aria-hidden className={cn(iconXs, 'shrink-0 text-fg-subtle')} />
        </span>
      </Tooltip>
    )
  }

  const value = scope.kind === 'project' ? `project:${scope.project.id}` : scope.kind
  return (
    <DropdownMenu open={open} onOpenChange={onOpenChange}>
      <Tooltip content={t('scope.label')} shortcut={`${modKeyLabel()}/`}>
        <DropdownMenuTrigger asChild>
          <button
            id={SCOPE_ID}
            type="button"
            aria-label={t('scope.change', { name })}
            className={cn(
              tokenClasses,
              'cursor-pointer transition-colors duration-(--duration-fast) ease-out hover:bg-glass-active data-[state=open]:bg-glass-active',
            )}
          >
            {icon}
            <span className="truncate">{name}</span>
            <ChevronDown aria-hidden className={cn(iconXs, 'shrink-0 text-fg-subtle')} />
          </button>
        </DropdownMenuTrigger>
      </Tooltip>
      <DropdownMenuContent align="start" className="max-h-80 overflow-y-auto">
        <DropdownMenuLabel>{t('scope.label')}</DropdownMenuLabel>
        <DropdownMenuRadioGroup
          value={unresolved ? undefined : value}
          onValueChange={(next) => {
            if (next === 'all') onChange({ kind: 'all' })
            else if (next === 'workspace') onChange({ kind: 'workspace' })
            else {
              const project = projects.find((item) => `project:${item.id}` === next)
              if (project) onChange({ kind: 'project', project })
            }
          }}
        >
          <DropdownMenuRadioItem value="all" icon={<Layers aria-hidden />}>
            {t('scope.all')}
          </DropdownMenuRadioItem>
          <DropdownMenuSeparator />
          <DropdownMenuRadioItem value="workspace" icon={<Building2 aria-hidden />}>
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
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
