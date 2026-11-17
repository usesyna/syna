import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { usePauseNotifications } from './api'
import { untilText } from './PersonStatus'
import { phoneDialogClasses } from './StatusDialog'
import { browserTimeZone, pauseUntil, toLocalInput } from './time'

/** Pauses notifications until a day and time the person picks. */
export function PauseDialog({ onClose }: { onClose: () => void }) {
  const { t, i18n } = useTranslation('account')
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const phone = useMediaQuery(PHONE)
  const pause = usePauseNotifications()
  const [value, setValue] = useState(() =>
    toLocalInput(pauseUntil('tomorrow', new Date(), browserTimeZone())),
  )
  const [problem, setProblem] = useState(false)

  function submit(event: FormEvent) {
    event.preventDefault()
    const until = value ? new Date(value) : null
    if (!until || until.getTime() <= Date.now()) {
      setProblem(true)
      return
    }
    pause.mutate(until, {
      onSuccess: () => {
        notify({
          title: t('menu.pausedToast', {
            until: untilText(t, until.toISOString(), i18n.language),
          }),
        })
        onClose()
      },
    })
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent
        aria-describedby={undefined}
        className={cn('w-96', phone && phoneDialogClasses)}
      >
        <form onSubmit={submit}>
          <DialogHeader title={t('pause.title')} />
          <DialogBody className="grid gap-3">
            {pause.isError ? <FormAlert>{errorMessage(pause.error)}</FormAlert> : null}
            <p className="text-sm">{t('pause.lead')}</p>
            <FormField
              label={t('pause.until')}
              error={problem ? t('status.clearAtPast') : undefined}
            >
              <Input
                type="datetime-local"
                autoFocus={!phone}
                value={value}
                min={toLocalInput(new Date())}
                onChange={(event) => {
                  setValue(event.target.value)
                  setProblem(false)
                }}
              />
            </FormField>
          </DialogBody>
          <DialogFooter>
            <Button onClick={onClose}>{tCommon('ui.cancel')}</Button>
            <Button type="submit" variant="primary" loading={pause.isPending}>
              {t('pause.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
