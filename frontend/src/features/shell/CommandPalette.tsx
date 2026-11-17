import { Command } from 'cmdk'
import { Search } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Kbd } from '@/components/ui/Kbd'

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
  /** Offered whatever is typed, named after the typed text, such as "Ask Syna about “…”". */
  withSearch?: (search: string) => string
  /** Receives what was typed in the palette. */
  onSelect: (search: string) => void
}

interface CommandPaletteProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  commands: PaletteCommand[]
}

function isPaletteShortcut(event: KeyboardEvent): boolean {
  return (event.metaKey || event.ctrlKey) && !event.altKey && event.key.toLowerCase() === 'k'
}

/** Search and jump anywhere. Opens with ⌘K or Ctrl+K, closes with Escape. */
export function CommandPalette({ open, onOpenChange, commands }: CommandPaletteProps) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const setOpen = (next: boolean) => {
    if (!next) setSearch('')
    onOpenChange(next)
  }

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (!isPaletteShortcut(event)) return
      event.preventDefault()
      if (open) setSearch('')
      onOpenChange(!open)
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [open, onOpenChange])

  const groups = new Map<string, PaletteCommand[]>()
  for (const command of commands) {
    groups.set(command.group, [...(groups.get(command.group) ?? []), command])
  }

  return (
    <DialogPrimitive.Root open={open} onOpenChange={setOpen}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-overlay" />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className="fixed top-[12vh] left-1/2 z-50 w-140 max-w-[calc(100vw-2rem)] -translate-x-1/2 overflow-hidden rounded-lg border border-border-strong bg-raised text-fg shadow-dialog outline-none"
        >
          <DialogPrimitive.Title className="sr-only">{t('palette.title')}</DialogPrimitive.Title>
          <Command label={t('palette.title')} loop>
            <div className="flex h-12 items-center gap-2.5 border-b border-border px-4">
              <Search aria-hidden className="text-fg-subtle" />
              <Command.Input
                autoFocus
                value={search}
                onValueChange={setSearch}
                placeholder={t('palette.placeholder')}
                className="h-full min-w-0 flex-1 bg-transparent text-md caret-accent outline-none placeholder:text-fg-subtle"
              />
              <Kbd>esc</Kbd>
            </div>
            <Command.List className="max-h-[min(360px,60vh)] overflow-y-auto p-1 text-sm">
              {/* A command that takes the typed text always matches: no "nothing matches". */}
              {search.trim() && commands.some((command) => command.withSearch) ? null : (
                <Command.Empty className="px-3 py-6 text-center text-fg-subtle">
                  {t('palette.empty')}
                </Command.Empty>
              )}
              {[...groups].map(([group, items]) => (
                <Command.Group
                  key={group}
                  heading={group}
                  className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:pt-2 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:text-fg-subtle"
                >
                  {items.map((command) => {
                    const typed = search.trim()
                    const label =
                      command.withSearch && typed ? command.withSearch(typed) : command.label
                    return (
                      <Command.Item
                        key={command.id}
                        value={`${command.id} ${label}`}
                        keywords={command.keywords}
                        forceMount={Boolean(command.withSearch && typed) || undefined}
                        onSelect={() => {
                          setOpen(false)
                          command.onSelect(typed)
                        }}
                        className="flex h-(--row-height) cursor-pointer items-center gap-2 rounded-xs px-2 font-medium select-none data-[selected=true]:bg-muted [&>svg]:text-fg-subtle"
                      >
                        {command.icon}
                        <span className="min-w-0 flex-1 truncate">{label}</span>
                        {command.hint ? (
                          <span className="text-xs text-fg-subtle">{command.hint}</span>
                        ) : null}
                      </Command.Item>
                    )
                  })}
                </Command.Group>
              ))}
            </Command.List>
            <div className="flex items-center gap-4 border-t border-border bg-subtle px-4 py-2 text-xs text-fg-subtle">
              <span className="inline-flex items-center gap-1.5">
                <Kbd>↑</Kbd>
                <Kbd>↓</Kbd>
                {t('palette.move')}
              </span>
              <span className="inline-flex items-center gap-1.5">
                <Kbd>↵</Kbd>
                {t('palette.open')}
              </span>
            </div>
          </Command>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}
