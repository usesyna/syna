import { CalendarClock, ChevronDown, Clock } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { ScheduleDialog } from './ScheduleDialog'
import { formatMoment, presets } from './time'

/**
 * "Send later" next to the send button: a few sensible moments, and a picker
 * for any other. Every moment is on the clock of the workspace.
 */
export function ScheduleMenu({
  zone,
  disabled,
  onPick,
}: {
  zone: string
  disabled: boolean
  onPick: (at: Date) => void
}) {
  const { t, i18n } = useTranslation('conversations')
  const [open, setOpen] = useState(false)
  const [picking, setPicking] = useState(false)
  // Looked at once per opening: the list does not move under the pointer.
  const list = useMemo(() => (open ? presets(new Date(), zone) : []), [open, zone])

  return (
    <>
      <DropdownMenu open={open} onOpenChange={setOpen}>
        <DropdownMenuTrigger asChild>
          <IconButton
            variant="primary"
            label={t('scheduled.menu')}
            icon={<ChevronDown aria-hidden className="stroke-2" />}
            disabled={disabled}
            className="w-5 rounded-l-none"
          />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" side="top" className="w-80">
          <DropdownMenuLabel>{t('scheduled.sendLater')}</DropdownMenuLabel>
          {list.map((preset) => (
            <DropdownMenuItem
              key={preset.id}
              icon={<Clock aria-hidden />}
              onSelect={() => onPick(preset.at)}
            >
              <span className="flex w-full items-baseline justify-between gap-3">
                {t(`scheduled.presets.${preset.id}`)}
                <span className="text-xs whitespace-nowrap text-fg-subtle">
                  {formatMoment(preset.at, zone, i18n.language)}
                </span>
              </span>
            </DropdownMenuItem>
          ))}
          <DropdownMenuSeparator />
          <DropdownMenuItem icon={<CalendarClock aria-hidden />} onSelect={() => setPicking(true)}>
            {t('scheduled.custom')}
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      {picking ? (
        <ScheduleDialog
          zone={zone}
          title={t('scheduled.dialogTitle')}
          confirmLabel={t('scheduled.confirm')}
          onConfirm={(at) => {
            setPicking(false)
            onPick(at)
          }}
          onClose={() => setPicking(false)}
        />
      ) : null}
    </>
  )
}
