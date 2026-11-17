import { Command, defaultFilter } from 'cmdk'
import { Search } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { useEffect, useState } from 'react'
import type { ComponentType, KeyboardEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { veilClasses } from '@/components/ui/Dialog'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { Spinner } from '@/components/ui/Spinner'
import { cn } from '@/lib/cn'

export interface PaletteCommand {
  id: string
  label: string
  /** Group heading, for example "Go to". Commands keep their order inside a group. */
  group: string
  icon?: ReactNode
  /** Extra words that should match, such as the parent project. */
  keywords?: string[]
  /** Trailing hint, such as a shortcut or the parent project. */
  hint?: ReactNode
  /** Where the command leads, so that ⌘↵ / Ctrl+Enter can open it in a new tab. */
  href?: string
  /** Offered whatever is typed, named after the typed text, such as "Ask Syna about “…”". */
  withSearch?: (search: string) => string
  /** Receives what was typed in the palette. */
  onSelect: (search: string) => void
}

/** What a search source found for the text typed in the palette. */
export interface PaletteSearchResults {
  /** Shown above the commands while something is typed, below them otherwise. */
  commands: PaletteCommand[]
  /** The last row, such as "Search everywhere for …". */
  footer?: PaletteCommand
  loading: boolean
}

export interface PaletteSearchProps {
  query: string
  onResults: (results: PaletteSearchResults) => void
}

interface CommandPaletteProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  commands: PaletteCommand[]
  /** Renders nothing: looks up what is typed and reports it with `onResults`. */
  search?: ComponentType<PaletteSearchProps>
}

function isPaletteShortcut(event: globalThis.KeyboardEvent): boolean {
  // ⌘⇧K belongs to quick capture.
  return (
    (event.metaKey || event.ctrlKey) &&
    !event.altKey &&
    !event.shiftKey &&
    event.key.toLowerCase() === 'k'
  )
}

const NO_RESULTS: PaletteSearchResults = { commands: [], loading: false }

/** The commands that match what is typed, by the same rules cmdk uses. */
function matching(commands: PaletteCommand[], query: string): PaletteCommand[] {
  const text = query.trim()
  if (!text) return commands
  return commands.filter(
    (command) =>
      command.withSearch !== undefined || defaultFilter(command.label, text, command.keywords) > 0,
  )
}

function grouped(commands: PaletteCommand[]): [string, PaletteCommand[]][] {
  const groups = new Map<string, PaletteCommand[]>()
  for (const command of commands) {
    groups.set(command.group, [...(groups.get(command.group) ?? []), command])
  }
  return [...groups]
}

/** Search and jump anywhere. Opens with ⌘K or Ctrl+K, closes with Escape. */
export function CommandPalette({
  open,
  onOpenChange,
  commands,
  search: SearchSource,
}: CommandPaletteProps) {
  const { t } = useTranslation()
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState('')
  const [found, setFound] = useState<PaletteSearchResults>(NO_RESULTS)

  useEffect(() => {
    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (!isPaletteShortcut(event)) return
      event.preventDefault()
      onOpenChange(!open)
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [open, onOpenChange])

  // Every opening starts from an empty field.
  const [wasOpen, setWasOpen] = useState(open)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) {
      setQuery('')
      setSelected('')
      setFound(NO_RESULTS)
    }
  }
  const changeOpen = onOpenChange

  // Found content comes first while typing; the same page found twice is listed once.
  const typed = query.trim() !== ''
  const foundIds = new Set(found.commands.map((command) => command.id))
  const matched = matching(commands, query).filter((command) => !foundIds.has(command.id))
  // While typing, the commands that take the text come last, after the footer.
  const local = typed ? matched.filter((command) => !command.withSearch) : matched
  const last = [
    ...(typed && found.footer ? [found.footer] : []),
    ...(typed ? matched.filter((command) => command.withSearch) : []),
  ]
  // Rows in the order they are drawn: grouped, then the last ones.
  const body = grouped(typed ? [...found.commands, ...local] : [...local, ...found.commands])
  const rows = [...body.flatMap(([, items]) => items), ...last]
  const active = rows.some((command) => command.id === selected) ? selected : (rows[0]?.id ?? '')

  const run = (command: PaletteCommand) => {
    changeOpen(false)
    command.onSelect(query.trim())
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'Enter' || !(event.metaKey || event.ctrlKey)) return
    const command = rows.find((row) => row.id === active)
    if (!command?.href) return
    event.preventDefault()
    window.open(command.href, '_blank', 'noopener')
    changeOpen(false)
  }

  const labelOf = (command: PaletteCommand) =>
    command.withSearch && typed ? command.withSearch(query.trim()) : command.label

  const renderItem = (command: PaletteCommand) => (
    <Command.Item
      key={command.id}
      value={command.id}
      onSelect={() => run(command)}
      className="flex h-8.5 cursor-pointer items-center gap-2.5 rounded-md px-2 font-medium select-none data-[selected=true]:bg-glass-accent data-[selected=true]:shadow-[inset_0_0_0_1px_color-mix(in_srgb,var(--color-secondary-text)_16%,transparent)] [&>svg]:shrink-0 [&>svg]:text-fg-subtle data-[selected=true]:[&>svg]:text-secondary-text"
    >
      {command.icon}
      <span className="min-w-0 flex-1 truncate">{labelOf(command)}</span>
      {command.hint ? (
        <span className="max-w-[40%] truncate text-xs font-normal text-fg-subtle">
          {command.hint}
        </span>
      ) : null}
    </Command.Item>
  )

  const groupClasses =
    '[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:pt-2 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:text-fg-subtle'

  return (
    <DialogPrimitive.Root open={open} onOpenChange={changeOpen}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={veilClasses} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className={cn(
            'glass-modal fixed top-[12vh] left-1/2 z-(--z-modal) w-160 max-w-[calc(100vw-2rem)] -translate-x-1/2 overflow-hidden rounded-xl text-sm text-fg outline-none',
            'data-[state=open]:anim-rise data-[state=closed]:anim-exit',
          )}
        >
          <DialogPrimitive.Title className="sr-only">{t('palette.title')}</DialogPrimitive.Title>
          {SearchSource ? <SearchSource query={query} onResults={setFound} /> : null}
          <Command
            label={t('palette.title')}
            loop
            shouldFilter={false}
            value={active}
            onValueChange={setSelected}
            onKeyDown={onKeyDown}
          >
            <div className="flex h-14 items-center gap-3 border-b border-glass-divider pr-4 pl-4.5">
              {found.loading ? (
                <Spinner className="text-fg-muted" />
              ) : (
                <Search aria-hidden className="text-fg-muted" />
              )}
              <Command.Input
                autoFocus
                value={query}
                onValueChange={(value) => {
                  setQuery(value)
                  setSelected('')
                }}
                placeholder={t('palette.placeholder')}
                className="h-full min-w-0 flex-1 bg-transparent text-[1.0625rem] font-medium caret-secondary-text outline-none placeholder:font-regular placeholder:text-fg-subtle"
              />
              <Kbd>esc</Kbd>
            </div>
            <Command.List className="max-h-[min(456px,64vh)] overflow-y-auto px-2 pt-1.5 pb-2">
              {rows.length === 0 && !found.loading ? (
                <Command.Empty className="px-3 py-6 text-center text-fg-subtle">
                  {t('palette.empty')}
                </Command.Empty>
              ) : null}
              {body.map(([group, items]) => (
                <Command.Group key={group} heading={group} className={groupClasses}>
                  {items.map(renderItem)}
                </Command.Group>
              ))}
              {last.length ? (
                <Command.Group className="mt-1 border-t border-glass-divider pt-1">
                  {last.map(renderItem)}
                </Command.Group>
              ) : null}
            </Command.List>
            <div className="flex h-9.5 items-center gap-4 border-t border-glass-divider bg-glass-hover px-4 text-xs text-fg-subtle max-[760px]:hidden">
              <span className="inline-flex items-center gap-1.5">
                <Kbd>↑</Kbd>
                <Kbd>↓</Kbd>
                {t('palette.move')}
              </span>
              <span className="inline-flex items-center gap-1.5">
                <Kbd>↵</Kbd>
                {t('palette.open')}
              </span>
              {rows.some((row) => row.href) ? (
                <span className="hidden items-center gap-1.5 sm:inline-flex">
                  <Kbd>{modKeyLabel()}↵</Kbd>
                  {t('palette.newTab')}
                </span>
              ) : null}
            </div>
          </Command>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}
