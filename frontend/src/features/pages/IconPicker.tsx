import { Dialog as DialogPrimitive } from 'radix-ui'
import { Shuffle } from 'lucide-react'
import type { ReactNode } from 'react'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { veilClasses } from '@/components/ui/Dialog'
import { useMenuReturnFocus } from '@/components/ui/DropdownMenu'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { iconSm } from '@/components/ui/icon'
import { ModalLayer } from '@/components/ui/layer'
import { EmojiGrid } from '@/features/conversations/emoji/EmojiGrid'
import { recentEmoji, rememberEmoji, useEmojiSections } from '@/features/conversations/emoji/data'
import { cn } from '@/lib/cn'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'

// Offered first, two rows: documents, decisions, people and states.
export const SUGGESTED_ICONS = [
  '📄',
  '📝',
  '📌',
  '📚',
  '📖',
  '🗂️',
  '✅',
  '❓',
  '💡',
  '🎯',
  '🧭',
  '🚀',
  '👥',
  '🤝',
  '📅',
  '📊',
]

// The icons given to pages are remembered apart from the emoji used in conversations.
const RECENT_KEY = 'syna.icon.recent'

/** On a phone the picker rises from the bottom edge, as wide as the screen allows. */
const sheetClasses = cn(
  'glass-modal fixed inset-x-(--shell-gap) bottom-(--sheet-bottom) z-(--z-modal) overflow-hidden rounded-xl pt-2 outline-none',
  'before:absolute before:top-1.5 before:left-1/2 before:h-1 before:w-9 before:-translate-x-1/2 before:rounded-full before:bg-border-control',
  'data-[state=open]:anim-sheet-up data-[state=closed]:anim-sheet-up-out',
)

interface IconPickerProps {
  value: string | null
  onChange: (icon: string | null) => void
  children: ReactNode
  /** Controlled from outside, for an entry in a menu that opens it. */
  open?: boolean
  onOpenChange?: (open: boolean) => void
}

/**
 * Picks the icon of a page, a database or a row: every emoji, searchable in the
 * language of the interface, with suggestions and the recent ones first.
 */
export function IconPicker({ value, onChange, children, open, onOpenChange }: IconPickerProps) {
  const { t } = useTranslation('pages')
  const phone = useMediaQuery(PHONE)
  // Opened from a page's menu, it gives the focus back to the menu's button.
  const returnFocus = useMenuReturnFocus()
  const [ownOpen, setOwnOpen] = useState(false)
  const isOpen = open ?? ownOpen
  const setOpen = onOpenChange ?? setOwnOpen
  const pick = (icon: string | null) => {
    if (icon) rememberEmoji(icon, RECENT_KEY)
    onChange(icon)
    setOpen(false)
  }
  const body = isOpen ? (
    <IconGrid value={value} onPick={pick} onRandom={onChange} autoFocus={!phone} />
  ) : null

  if (phone) {
    return (
      <DialogPrimitive.Root open={isOpen} onOpenChange={setOpen}>
        <DialogPrimitive.Trigger asChild>{children}</DialogPrimitive.Trigger>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className={veilClasses} />
          <DialogPrimitive.Content
            aria-describedby={undefined}
            className={sheetClasses}
            // No keyboard rising over the grid, and no action under the first tap: the sheet
            // itself takes the focus.
            onOpenAutoFocus={(event) => {
              event.preventDefault()
              const sheet = event.currentTarget as HTMLElement
              sheet.focus()
            }}
            onCloseAutoFocus={(event) => returnFocus?.(event)}
          >
            <DialogPrimitive.Title className="sr-only">{t('icon.label')}</DialogPrimitive.Title>
            <ModalLayer>{body}</ModalLayer>
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
    )
  }
  return (
    <Popover open={isOpen} onOpenChange={setOpen}>
      <PopoverTrigger asChild>{children}</PopoverTrigger>
      <PopoverContent
        align="start"
        aria-label={t('icon.label')}
        onCloseAutoFocus={(event) => returnFocus?.(event)}
        className="w-[min(22rem,calc(100vw-1rem))] p-0"
      >
        {body}
      </PopoverContent>
    </Popover>
  )
}

function IconGrid({
  value,
  onPick,
  onRandom,
  autoFocus,
}: {
  value: string | null
  onPick: (icon: string | null) => void
  onRandom: (icon: string) => void
  autoFocus: boolean
}) {
  const { t } = useTranslation('pages')
  const sections = useEmojiSections({ standardOnly: true })
  const leading = useMemo(
    () => [
      { id: 'suggested', label: t('icon.suggested'), values: SUGGESTED_ICONS },
      { id: 'recent', label: t('icon.recent'), values: recentEmoji(RECENT_KEY) },
    ],
    [t],
  )
  // Any emoji but a flag; the picker stays open, so another try is one click away.
  const random = () => {
    const pool = (sections.data ?? [])
      .filter((section) => section.id !== 'flags')
      .flatMap((section) => section.entries)
    const choice = pool[Math.floor(Math.random() * pool.length)]
    if (choice) onRandom(choice.value)
  }
  return (
    <EmojiGrid
      standardOnly
      autoFocus={autoFocus}
      leading={leading}
      onPick={onPick}
      header={
        <div className="flex items-center gap-1 px-3 pt-2">
          <span className="mr-auto text-xs font-semibold text-fg-subtle">{t('icon.label')}</span>
          <Button size="xs" variant="ghost" onClick={random} disabled={!sections.data}>
            <Shuffle aria-hidden className={iconSm} />
            {t('icon.random')}
          </Button>
          {value ? (
            <Button size="xs" variant="ghost" onClick={() => onPick(null)}>
              {t('icon.remove')}
            </Button>
          ) : null}
        </div>
      }
    />
  )
}
