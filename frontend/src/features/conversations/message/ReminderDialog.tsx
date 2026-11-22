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
  const [value, setValue] = useState(() => toLocalInput(new Date(Date.now() + 60 * 60_000)))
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
            const at = new Date(value)
            if (!(at.getTime() > Date.now())) {
              setPast(true)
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
                  setValue(event.target.value)
                  setPast(false)
                  reminder.reset()
                }}
                disabled={reminder.isPending}
              />
            </FormField>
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
