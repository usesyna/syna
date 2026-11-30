import {
  Building2,
  Check,
  ChevronDown,
  ChevronRight,
  FolderClosed,
  Globe,
  Lock,
  Search,
  X,
} from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { useCallback, useEffect, useId, useRef, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { Workspace } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { IconButton } from '@/components/ui/Button'
import { Dialog, DialogContent, DialogTrigger } from '@/components/ui/Dialog'
import { iconSm, iconXs } from '@/components/ui/icon'
import { Kbd } from '@/components/ui/Kbd'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { Tooltip } from '@/components/ui/Tooltip'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { scopeKey } from './scope'
import type { Scope, ScopePlaces } from './scope'

/** The name of a scope: every workspace, a workspace, or a workspace and its project. */
export function useScopeName(): (scope: Scope) => string {
  const { t } = useTranslation('ask')
  const label = useWorkspaceLabel()
  return useCallback(
    (scope: Scope) =>
      scope.kind === 'all'
        ? t('scope.all')
        : scope.kind === 'project'
          ? `${label(scope.workspace)} / ${scope.project.name}`
          : label(scope.workspace),
    [t, label],
  )
}

/** The glyph of a scope; a lock when the one asked for is not available. */
export function ScopeIcon({ scope, className }: { scope: Scope | null; className?: string }) {
  const classes = cn(iconSm, 'shrink-0 text-fg-subtle', className)
  if (!scope) return <Lock aria-hidden className={classes} />
  if (scope.kind === 'all') return <Globe aria-hidden className={classes} />
  if (scope.kind === 'project') return <FolderClosed aria-hidden className={classes} />
  return <WorkspaceGlyph workspace={scope.workspace} className={classes} />
}

function WorkspaceGlyph({ workspace, className }: { workspace: Workspace; className?: string }) {
  return workspace.icon ? (
    <Avatar name={workspace.name} icon={workspace.icon} shape="square" size="xs" decorative />
  ) : (
    <Building2 aria-hidden className={className} />
  )
}

/** A workspace's mark in the tree: its emoji, or a building, in a small square. */
function Mark({ children }: { children: ReactNode }) {
  return (
    <span
      aria-hidden
      className="grid size-5 shrink-0 place-items-center overflow-hidden rounded-xs border border-border-strong bg-muted text-fg-muted [&_svg]:size-3"
    >
      {children}
    </span>
  )
}

interface Row {
  key: string
  scope: Scope
  label: string
  /** The workspace of a project, said beside it while filtering. */
  meta?: string
  child?: boolean
  /** A workspace whose projects can be shown. */
  expandable?: boolean
  expanded?: boolean
  /** The workspace row a project row belongs to. */
  parent?: string
}

interface ScopePickerProps {
  /** The chosen scope; null when the one asked for is not available. */
  value: Scope | null
  /** What can be chosen: the screen reads it once. */
  places: ScopePlaces
  onChange: (scope: Scope) => void
  open: boolean
  onOpenChange: (open: boolean) => void
  /** The button that opens the picker. */
  children: ReactNode
  tooltip?: { content: string; shortcut?: string }
  /** What the highlighted scope means here (Ask: the agent and the model), under the list. */
  details?: (scope: Scope) => ReactNode
  /** Where the keyboard goes once a scope is chosen; by default, back to the button. */
  afterChoose?: () => void
}

/**
 * Where to search, as a tree: every workspace on top, then each workspace the person reads,
 * which opens onto its projects. The filter keeps the keyboard: arrows move, right shows a
 * workspace's projects, Enter chooses. Search and Ask Syna use the same one.
 */
export function ScopePicker({
  value,
  places,
  onChange,
  open,
  onOpenChange,
  children,
  tooltip,
  details,
  afterChoose,
}: ScopePickerProps) {
  const { t } = useTranslation('ask')
  const phone = useMediaQuery(PHONE)
  const chose = useRef(false)
  const choose = (scope: Scope) => {
    chose.current = true
    onChange(scope)
    onOpenChange(false)
  }
  const onCloseAutoFocus = (event: Event) => {
    if (chose.current && afterChoose) {
      event.preventDefault()
      afterChoose()
    }
    chose.current = false
  }
  const body = (
    <PickerBody
      value={value}
      places={places}
      onChoose={choose}
      onClose={() => onOpenChange(false)}
      details={details}
    />
  )

  if (phone) {
    return (
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogTrigger asChild>{children}</DialogTrigger>
        <DialogContent
          aria-describedby={undefined}
          onCloseAutoFocus={onCloseAutoFocus}
          className="top-auto right-0 bottom-0 left-0 flex max-h-[85dvh] w-full max-w-none translate-x-0 translate-y-0 flex-col rounded-b-none"
        >
          <DialogPrimitive.Title className="sr-only">{t('picker.places')}</DialogPrimitive.Title>
          {body}
        </DialogContent>
      </Dialog>
    )
  }
  const trigger = <PopoverTrigger asChild>{children}</PopoverTrigger>
  return (
    <Popover open={open} onOpenChange={onOpenChange}>
      {tooltip ? (
        <Tooltip content={tooltip.content} shortcut={tooltip.shortcut}>
          {trigger}
        </Tooltip>
      ) : (
        trigger
      )}
      <PopoverContent
        aria-label={t('picker.places')}
        onCloseAutoFocus={onCloseAutoFocus}
        className="flex max-h-(--radix-popover-content-available-height) w-104 flex-col overflow-hidden p-0"
      >
        {body}
      </PopoverContent>
    </Popover>
  )
}

function PickerBody({
  value,
  places,
  onChoose,
  onClose,
  details,
}: {
  value: Scope | null
  places: ScopePlaces
  onChoose: (scope: Scope) => void
  onClose: () => void
  details?: (scope: Scope) => ReactNode
}) {
  const { t } = useTranslation('ask')
  const label = useWorkspaceLabel()
  const name = useScopeName()
  const listId = useId()
  const [text, setText] = useState('')
  // The workspace of the chosen project starts open, so that the choice shows.
  const [expanded, setExpanded] = useState<Set<string>>(
    () => new Set(value?.kind === 'project' ? [value.workspace.id] : []),
  )
  const chosen = value ? scopeKey(value) : null
  const [active, setActive] = useState<string | null>(chosen)

  const term = text.trim().toLocaleLowerCase()
  const matches = (words: string) => words.toLocaleLowerCase().includes(term)
  const rows: Row[] = []
  const all: Scope = { kind: 'all' }
  if (!term || matches(t('scope.all'))) {
    rows.push({ key: scopeKey(all), scope: all, label: t('scope.all') })
  }
  for (const workspace of places.workspaces) {
    const workspaceName = label(workspace)
    const own = places.projects.filter((project) => project.workspace_id === workspace.id)
    // A workspace with only its first project has nothing narrower to offer.
    const projects = own.length > 1 ? own : []
    const named = !term || matches(workspaceName)
    const shown = named ? projects : projects.filter((project) => matches(project.name))
    if (!named && !shown.length) continue
    const scope: Scope = { kind: 'workspace', workspace }
    const key = scopeKey(scope)
    const open = term ? shown.length > 0 : expanded.has(workspace.id)
    if (named) {
      rows.push({
        key,
        scope,
        label: workspaceName,
        expandable: !term && projects.length > 0,
        expanded: open,
      })
    }
    if (!open) continue
    for (const project of shown) {
      const child: Scope = { kind: 'project', workspace, project }
      rows.push({
        key: scopeKey(child),
        scope: child,
        label: project.name,
        meta: term ? workspaceName : undefined,
        child: true,
        parent: key,
      })
    }
  }

  const current = rows.find((row) => row.key === active) ?? rows[0]
  const optionId = (key: string) => `${listId}-${key.replace(/[^\w-]/g, '-')}`
  useEffect(() => {
    if (!current) return
    document.getElementById(optionId(current.key))?.scrollIntoView({ block: 'nearest' })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current?.key])

  const toggle = (workspaceId: string, open: boolean) =>
    setExpanded((before) => {
      const next = new Set(before)
      if (open) next.add(workspaceId)
      else next.delete(workspaceId)
      return next
    })

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    const index = current ? rows.indexOf(current) : -1
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      if (!rows.length) return
      const step = event.key === 'ArrowDown' ? 1 : -1
      setActive(rows[Math.min(rows.length - 1, Math.max(0, index + step))]!.key)
    } else if (event.key === 'ArrowRight' && current?.expandable) {
      event.preventDefault()
      if (!current.expanded) toggle(workspaceIdOf(current), true)
      else if (rows[index + 1]?.parent === current.key) setActive(rows[index + 1]!.key)
    } else if (event.key === 'ArrowLeft' && !term && current) {
      if (current.child && current.parent) {
        event.preventDefault()
        setActive(current.parent)
      } else if (current.expanded) {
        event.preventDefault()
        toggle(workspaceIdOf(current), false)
      }
    } else if (event.key === 'Enter') {
      event.preventDefault()
      if (current) onChoose(current.scope)
    }
  }

  return (
    <>
      <div className="flex min-h-10 shrink-0 items-center gap-2 border-b border-glass-divider px-3 focus-within:shadow-[inset_0_-1px_var(--color-focus)]">
        <Search aria-hidden className={cn(iconSm, 'shrink-0 text-fg-subtle')} />
        <input
          type="search"
          role="combobox"
          aria-label={t('picker.filter')}
          aria-autocomplete="list"
          aria-expanded
          aria-controls={listId}
          aria-activedescendant={current ? optionId(current.key) : undefined}
          autoComplete="off"
          spellCheck={false}
          placeholder={t('picker.filter')}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={onKeyDown}
          className="h-10 min-w-0 flex-1 bg-transparent text-sm text-fg outline-none placeholder:text-fg-subtle [&::-webkit-search-cancel-button]:appearance-none"
        />
        <IconButton
          size="xs"
          label={t('picker.close')}
          icon={<X aria-hidden className={iconXs} />}
          onClick={onClose}
        />
      </div>
      <div
        id={listId}
        role="listbox"
        aria-label={t('picker.places')}
        className="grid min-h-0 flex-1 content-start gap-0.5 overflow-y-auto p-2 sm:max-h-88"
      >
        {rows.map((row, index) => (
          <div key={row.key} className="contents">
            {!term && row.scope.kind === 'workspace' && rows[index - 1]?.scope.kind === 'all' ? (
              <p role="presentation" className="px-2 py-1.5 text-xs font-semibold text-fg-muted">
                {t('picker.workspaces')}
              </p>
            ) : null}
            <div className="flex min-w-0 items-center gap-0.5">
              {row.scope.kind === 'all' ? null : row.expandable ? (
                <IconButton
                  size="xs"
                  tabIndex={-1}
                  aria-expanded={row.expanded}
                  label={t(row.expanded ? 'picker.collapse' : 'picker.expand', { name: row.label })}
                  icon={row.expanded ? <ChevronDown aria-hidden /> : <ChevronRight aria-hidden />}
                  onClick={() => toggle(workspaceIdOf(row), !row.expanded)}
                  className="w-6 shrink-0"
                />
              ) : (
                <span aria-hidden className="w-6 shrink-0" />
              )}
              <div
                id={optionId(row.key)}
                role="option"
                aria-selected={row.key === chosen}
                onClick={() => onChoose(row.scope)}
                onPointerMove={() => row.key !== current?.key && setActive(row.key)}
                className={cn(
                  'flex min-h-9 min-w-0 flex-1 cursor-pointer items-center gap-2 rounded-sm border border-transparent px-2 py-1 text-left text-sm text-fg',
                  'transition-colors duration-(--duration-fast) ease-out',
                  row.child && 'pl-6',
                  row.key === current?.key && 'bg-glass-accent',
                  row.key === chosen &&
                    'border-border-strong bg-secondary-soft font-semibold text-secondary-text',
                )}
              >
                {row.scope.kind === 'all' ? (
                  <Mark>
                    <Globe />
                  </Mark>
                ) : row.scope.kind === 'workspace' ? (
                  <Mark>
                    {row.scope.workspace.icon ? (
                      <span className="text-xs leading-none">{row.scope.workspace.icon}</span>
                    ) : (
                      <Building2 />
                    )}
                  </Mark>
                ) : (
                  <FolderClosed aria-hidden className={cn(iconSm, 'shrink-0 text-fg-muted')} />
                )}
                <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{row.label}</span>
                {row.meta ? (
                  <span className="max-w-[40%] shrink-0 truncate text-xs font-normal text-fg-subtle">
                    {row.meta}
                  </span>
                ) : null}
                {row.key === chosen ? (
                  <Check aria-hidden className={cn(iconSm, 'shrink-0 text-secondary-text')} />
                ) : null}
              </div>
            </div>
          </div>
        ))}
        {rows.length ? null : (
          <p role="status" className="p-3 text-sm text-fg-muted">
            {t('picker.none')}
          </p>
        )}
      </div>
      {details ? (
        <div className="grid shrink-0 gap-1 border-t border-border bg-panel px-3 py-2 text-xs">
          <p className="text-fg-muted">{name(current?.scope ?? value ?? { kind: 'all' })}</p>
          {details(current?.scope ?? value ?? { kind: 'all' })}
        </div>
      ) : null}
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-t border-glass-divider px-3 py-2 text-xs text-fg-muted">
        <span>{t('picker.here')}</span>
        <span className="flex-1" />
        <span aria-hidden className="inline-flex items-center gap-1 max-sm:hidden">
          <Kbd>↑</Kbd>
          <Kbd>↓</Kbd>
          <span className="mr-1.5">{t('picker.choose')}</span>
          <Kbd>→</Kbd>
          <span className="mr-1.5">{t('picker.projects')}</span>
          <Kbd>↵</Kbd>
          <span>{t('picker.confirm')}</span>
        </span>
      </div>
    </>
  )
}

function workspaceIdOf(row: Row): string {
  return row.scope.kind === 'all' ? '' : row.scope.workspace.id
}
