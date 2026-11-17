import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { earliest, formatMoment, fromFields, toFields } from './time'

/**
 * Picks the moment of a scheduled message on the wall clock of the workspace,
 * and says in words what that moment is. Used to schedule and to reschedule.
 */
export function ScheduleDialog({
  zone,
  initial,
  busy = false,
  title,
  confirmLabel,
  onConfirm,
  onClose,
}: {
  zone: string
  initial?: Date
  busy?: boolean
  title: string
  confirmLabel: string
  onConfirm: (at: Date) => void
  onClose: () => void
}) {
  const { t, i18n } = useTranslation('conversations')
  const [now] = useState(() => new Date())
  const start =
    initial && initial.getTime() > earliest(now).getTime() ? initial : tomorrowMorning(now, zone)
  const [date, setDate] = useState(() => toFields(start, zone).date)
  const [time, setTime] = useState(() => toFields(start, zone).time)
  const at = fromFields(date, time, zone)
  const tooSoon = at !== null && at.getTime() < earliest(now).getTime()
  const today = toFields(now, zone).date

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="w-110">
        <DialogHeader title={title} />
        <DialogBody className="grid gap-4">
          <div className="grid grid-cols-2 gap-3">
            <FormField label={t('scheduled.date')}>
              <Input
                type="date"
                min={today}
                value={date}
                onChange={(e) => setDate(e.target.value)}
              />
            </FormField>
            <FormField label={t('scheduled.time')}>
              <Input type="time" value={time} onChange={(e) => setTime(e.target.value)} />
            </FormField>
          </div>
          <p
            role={tooSoon || !at ? 'alert' : 'status'}
            className={tooSoon || !at ? 'text-sm text-danger-text' : 'text-sm text-fg-muted'}
          >
            {!at
              ? t('scheduled.incomplete')
              : tooSoon
                ? t('scheduled.tooSoon')
                : t('scheduled.willSend', {
                    when: formatMoment(at, zone, i18n.language, now),
                    zone: zone.replace(/_/g, ' '),
                  })}
          </p>
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button>{t('scheduled.cancel')}</Button>
          </DialogClose>
          <Button
            variant="primary"
            loading={busy}
            disabled={!at || tooSoon}
            onClick={() => at && onConfirm(at)}
          >
            {confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function tomorrowMorning(now: Date, zone: string): Date {
  const next = new Date(now.getTime() + 86_400_000)
  const { date } = toFields(next, zone)
  return fromFields(date, '09:00', zone) ?? next
}
