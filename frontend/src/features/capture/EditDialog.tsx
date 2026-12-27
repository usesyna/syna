import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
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
import { Input, Textarea } from '@/components/ui/Input'
import { useUpdateCapture } from './api'
import type { Capture } from './api'
import { LIMITS } from './draft'

interface EditDialogProps {
  capture: Capture | null
  onClose: () => void
}

/** Change the title, the selected text or the note of a capture before filing it. */
export function EditDialog({ capture, onClose }: EditDialogProps) {
  return (
    <Dialog open={capture !== null} onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-135 flex-col">
        {capture ? <EditForm capture={capture} onClose={onClose} /> : null}
      </DialogContent>
    </Dialog>
  )
}

function EditForm({ capture, onClose }: { capture: Capture; onClose: () => void }) {
  const { t } = useTranslation('capture')
  const { t: tCommon } = useTranslation()
  const [title, setTitle] = useState(capture.title ?? '')
  const [text, setText] = useState(capture.text ?? '')
  const [note, setNote] = useState(capture.note ?? '')
  const update = useUpdateCapture()

  function submit(event: FormEvent) {
    event.preventDefault()
    update.mutate({ id: capture.id, title, text, note }, { onSuccess: onClose })
  }

  return (
    <form onSubmit={submit} className="flex min-h-0 flex-col">
      <DialogHeader title={t('edit.title')} />
      <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
        {update.isError ? <FormAlert>{errorMessage(update.error)}</FormAlert> : null}
        <FormField label={t('form.title')}>
          <Input
            autoFocus
            value={title}
            maxLength={LIMITS.title}
            onChange={(event) => setTitle(event.target.value)}
          />
        </FormField>
        <FormField label={t('form.text')}>
          <Textarea
            rows={4}
            value={text}
            maxLength={LIMITS.text}
            onChange={(event) => setText(event.target.value)}
          />
        </FormField>
        <FormField label={t('form.note')}>
          <Textarea
            rows={3}
            value={note}
            maxLength={LIMITS.note}
            onChange={(event) => setNote(event.target.value)}
          />
        </FormField>
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{tCommon('ui.cancel')}</Button>
        </DialogClose>
        <Button type="submit" variant="primary" loading={update.isPending}>
          {t('edit.save')}
        </Button>
      </DialogFooter>
    </form>
  )
}
