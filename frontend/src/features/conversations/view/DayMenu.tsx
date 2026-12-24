import { ChevronDown } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Input } from '@/components/ui/Input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { cn } from '@/lib/cn'

/** A place in the history: a day, its beginning or its end. */
export type Place = Date | 'start' | 'latest'

function daysAgo(days: number): Date {
  const now = new Date()
  return new Date(now.getFullYear(), now.getMonth(), now.getDate() - days)
}

/** The day being read, and the way to another one. */
export function DayMenu({
  label,
  onJump,
  className,
}: {
  label: string
  onJump: (place: Place) => void
  className?: string
}) {
  const { t } = useTranslation('conversations')
  const [open, setOpen] = useState(false)
  const jump = (place: Place) => {
    setOpen(false)
    onJump(place)
  }
  const places: [string, Place][] = [
    [t('days.latest'), 'latest'],
    [t('days.lastWeek'), daysAgo(7)],
    [t('days.lastMonth'), daysAgo(30)],
    [t('days.start'), 'start'],
  ]
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={t('days.menu', { day: label })}
          className={cn(
            'press inline-flex h-7 cursor-pointer items-center gap-1 rounded-full bg-raised pr-2 pl-3 text-xs font-semibold text-fg-muted ring-1 ring-border hover:text-fg hover:ring-border-strong focus-visible:shadow-focus focus-visible:outline-none',
            className,
          )}
        >
          {label}
          <ChevronDown aria-hidden className="size-3.5 text-fg-subtle" />
        </button>
      </PopoverTrigger>
      <PopoverContent align="center" className="w-60 p-1.5">
        <p className="px-2 pt-1 pb-1.5 text-xs font-semibold text-fg-subtle">{t('days.jump')}</p>
        {places.map(([name, place]) => (
          <button
            key={name}
            type="button"
            onClick={() => jump(place)}
            className="flex h-8 w-full cursor-pointer items-center rounded-sm px-2 text-left text-sm hover:bg-glass-hover focus-visible:bg-glass-hover focus-visible:outline-none"
          >
            {name}
          </button>
        ))}
        <label className="mt-1 grid gap-1 border-t border-glass-divider px-2 pt-2 pb-1 text-xs text-fg-subtle">
          {t('days.pick')}
          <Input
            type="date"
            max={new Date().toLocaleDateString('sv')}
            onChange={(event) => {
              // A year being typed goes through dates of the first centuries.
              const day = new Date(`${event.target.value}T00:00`)
              if (day.getFullYear() > 1970) jump(day)
            }}
          />
        </label>
      </PopoverContent>
    </Popover>
  )
}
