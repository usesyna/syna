import { Command } from 'cmdk'
import { Search } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { useEffect } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { veilClasses } from '@/components/ui/Dialog'
import { Kbd } from '@/components/ui/Kbd'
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
  onSelect: () => void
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

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (!isPaletteShortcut(event)) return
      event.preventDefault()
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
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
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
          <Command label={t('palette.title')} loop>
            <div className="flex h-14 items-center gap-3 border-b border-glass-divider pr-4 pl-4.5">
              <Search aria-hidden className="text-fg-muted" />
              <Command.Input
                autoFocus
                placeholder={t('palette.placeholder')}
                className="h-full min-w-0 flex-1 bg-transparent text-[1.0625rem] font-medium caret-secondary-text outline-none placeholder:font-regular placeholder:text-fg-subtle"
              />
              <Kbd>esc</Kbd>
            </div>
            <Command.List className="max-h-[min(456px,64vh)] overflow-y-auto px-2 pt-1.5 pb-2">
              <Command.Empty className="px-3 py-6 text-center text-fg-subtle">
                {t('palette.empty')}
              </Command.Empty>
              {[...groups].map(([group, items]) => (
                <Command.Group
                  key={group}
                  heading={group}
                  className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:pt-2 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:text-fg-subtle"
                >
                  {items.map((command) => (
                    <Command.Item
                      key={command.id}
                      value={`${command.id} ${command.label}`}
                      keywords={command.keywords}
                      onSelect={() => {
                        onOpenChange(false)
                        command.onSelect()
                      }}
                      className="flex h-8.5 cursor-pointer items-center gap-2.5 rounded-md px-2 font-medium select-none data-[selected=true]:bg-glass-accent data-[selected=true]:shadow-[inset_0_0_0_1px_color-mix(in_srgb,var(--color-secondary-text)_16%,transparent)] [&>svg]:text-fg-subtle data-[selected=true]:[&>svg]:text-secondary-text"
                    >
                      {command.icon}
                      <span className="min-w-0 flex-1 truncate">{command.label}</span>
                      {command.hint ? (
                        <span className="text-xs text-fg-subtle">{command.hint}</span>
                      ) : null}
                    </Command.Item>
                  ))}
                </Command.Group>
              ))}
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
            </div>
          </Command>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}
