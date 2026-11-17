import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { ChoiceList } from '@/components/ChoiceList'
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
import { Textarea } from '@/components/ui/Input'
import { useToast } from '@/lib/toast'
import { useInvalidateMemory } from './api'
import type { ReportReason } from './api'

interface ReportDialogProps {
  itemId: string
  open: boolean
  onOpenChange: (open: boolean) => void
}

/** Tells the editors of the project that something is wrong or outdated. */
export function ReportDialog({ itemId, open, onOpenChange }: ReportDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-120">
        {open ? <ReportForm itemId={itemId} onDone={() => onOpenChange(false)} /> : null}
      </DialogContent>
    </Dialog>
  )
}

function ReportForm({ itemId, onDone }: { itemId: string; onDone: () => void }) {
  const { t } = useTranslation('memories')
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const invalidate = useInvalidateMemory()
  const [reason, setReason] = useState<ReportReason>('wrong')
  const [note, setNote] = useState('')

  const send = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/memory/items/{item_id}/reports', {
          params: { path: { item_id: itemId } },
          body: { reason, note: note.trim() || null },
        }),
      ),
    onSuccess: async () => {
      await invalidate()
      notify({ title: t('report.sent'), description: t('report.sentBody') })
      onDone()
    },
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    send.mutate()
  }

  return (
    <form onSubmit={submit}>
      <DialogHeader title={t('report.title')} />
      <DialogBody className="space-y-4">
        <DialogDescription>{t('report.lead')}</DialogDescription>
        <ChoiceList<ReportReason>
          legend={t('report.reason')}
          value={reason}
          onValueChange={setReason}
          choices={[
            { value: 'wrong', label: t('report.wrong'), description: t('report.wrongHelp') },
            {
              value: 'outdated',
              label: t('report.outdated'),
              description: t('report.outdatedHelp'),
            },
          ]}
        />
        <FormField label={t('report.note')} optional help={t('report.noteHelp')}>
          <Textarea
            rows={3}
            maxLength={2000}
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
        </FormField>
        {send.isError ? <FormAlert>{errorMessage(send.error)}</FormAlert> : null}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{tCommon('ui.cancel')}</Button>
        </DialogClose>
        <Button type="submit" variant="primary" loading={send.isPending}>
          {t('report.submit')}
        </Button>
      </DialogFooter>
    </form>
  )
}
