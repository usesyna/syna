import type { ReactNode } from 'react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'

// A short, useful set: documents, decisions, people, places and states.
const ICONS = [
  '📄',
  '📝',
  '📌',
  '📎',
  '📚',
  '📖',
  '🗂️',
  '🗃️',
  '✅',
  '☑️',
  '❗',
  '❓',
  '💡',
  '🎯',
  '🚀',
  '🧭',
  '⚙️',
  '🛠️',
  '🔒',
  '🔑',
  '🛡️',
  '🧪',
  '🐞',
  '🔧',
  '👋',
  '🤝',
  '👥',
  '🧑‍💻',
  '🗣️',
  '📣',
  '💬',
  '✉️',
  '📅',
  '⏱️',
  '📈',
  '📊',
  '💰',
  '🧾',
  '🏁',
  '🗺️',
  '🏢',
  '🏠',
  '🌍',
  '🌱',
  '🔥',
  '⭐',
  '❤️',
  '🎉',
]

interface IconPickerProps {
  value: string | null
  onChange: (icon: string | null) => void
  children: ReactNode
}

/** Picks the icon of a page from a small grid; arrow keys and Tab move through it. */
export function IconPicker({ value, onChange, children }: IconPickerProps) {
  const { t } = useTranslation('pages')
  const [open, setOpen] = useState(false)
  const pick = (icon: string | null) => {
    onChange(icon)
    setOpen(false)
  }
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>{children}</PopoverTrigger>
      <PopoverContent className="w-auto p-2" aria-label={t('icon.label')}>
        <div role="group" aria-label={t('icon.label')} className="grid grid-cols-8 gap-0.5">
          {ICONS.map((icon) => (
            <button
              key={icon}
              type="button"
              aria-label={icon}
              aria-pressed={icon === value}
              onClick={() => pick(icon)}
              className="grid size-8 cursor-pointer place-items-center rounded-sm text-lg transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover aria-pressed:bg-glass-accent"
            >
              {icon}
            </button>
          ))}
        </div>
        {value ? (
          <div className="mt-2 flex justify-end border-t border-border pt-2">
            <Button size="sm" variant="ghost" onClick={() => pick(null)}>
              {t('icon.remove')}
            </Button>
          </div>
        ) : null}
      </PopoverContent>
    </Popover>
  )
}
