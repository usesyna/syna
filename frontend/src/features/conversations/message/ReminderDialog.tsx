import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { toLocalInput } from '@/features/account/status/time'
import { fullMoment } from '../time'
import { setMessageReminder } from '../api'

function resolveTime(value: string, now: number): Date | null {
  const first = new Date(value)
  if (!Number.isFinite(first.getTime())) return null
  if (first.getTime() > now) return first

  // Local parsing picks the first occurrence. The following day's offset
  // tells us how far the clock moved back, including non-hour changes.
  const tomorrow = new Date(first.getTime() + 86_400_000)
  const shift = tomorrow.getTimezoneOffset() - first.getTimezoneOffset()
  const later = new Date(first.getTime() + shift * 60_000)
  return shift > 0 && later.getTime() > now && toLocalInput(later) === toLocalInput(first)
    ? later
    : null
}

export function ReminderDialog({
  messageId,
  onClose,
  onSaved,
  restoreFocus,
}: {
  messageId: string
  onClose: () => void
  onSaved: (text: string) => void
  restoreFocus: () => void
}) {
  const { t, i18n } = useTranslation('conversations')
  const { t: common } = useTranslation()
  const [{ value, at }, setChoice] = useState(() => {
    const now = Date.now()
    const value = toLocalInput(new Date(now + 60 * 60_000))
    return { value, at: resolveTime(value, now) }
  })
  const [past, setPast] = useState(false)
  const reminder = useMutation({
    mutationFn: (at: Date) => setMessageReminder(messageId, at),
    onSuccess: ({ due_at }) => {
      onSaved(t('reminder.saved', { when: fullMoment(due_at, i18n.language) }))
      onClose()
    },
  })
  const rejectedTime =
    reminder.error instanceof ApiError && reminder.error.code === 'message_reminder.past'
  const targetMissing = reminder.error instanceof ApiError && reminder.error.status === 404

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="w-96" onCloseAutoFocus={restoreFocus}>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            const now = Date.now()
            if (!at || at.getTime() <= now) {
              const next = resolveTime(value, now)
              setChoice({ value, at: next })
              setPast(!next)
              return
            }
            if (!reminder.isPending) reminder.mutate(at)
          }}
        >
          <DialogHeader title={t('reminder.title')} />
          <DialogBody className="grid gap-3">
            <DialogDescription className="text-sm">{t('reminder.description')}</DialogDescription>
            {reminder.isError && !rejectedTime && (
              <FormAlert>
                {targetMissing ? t('reminder.unavailable') : errorMessage(reminder.error)}
              </FormAlert>
            )}
            <FormField
              label={t('reminder.when')}
              error={past || rejectedTime ? t('reminder.future') : undefined}
            >
              <Input
                type="datetime-local"
                required
                value={value}
                onChange={(event) => {
                  const value = event.target.value
                  setChoice({ value, at: resolveTime(value, Date.now()) })
                  setPast(false)
                  reminder.reset()
                }}
                disabled={reminder.isPending}
              />
            </FormField>
            <p role="status" className="text-sm text-fg-muted">
              {at &&
                t('reminder.preview', {
                  when: new Intl.DateTimeFormat(i18n.language, {
                    hour: '2-digit',
                    minute: '2-digit',
                    hourCycle: 'h23',
                    timeZoneName: 'shortOffset',
                  }).format(at),
                })}
            </p>
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button>{common('ui.cancel')}</Button>
            </DialogClose>
            <Button type="submit" variant="primary" loading={reminder.isPending}>
              {t('reminder.confirm')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
