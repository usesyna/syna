import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { ChoiceList } from '@/components/ChoiceList'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Textarea } from '@/components/ui/Input'
import { useToast } from '@/lib/toast'
import { useReportOptions, useSendReport } from './api'
import type { Reason, ReportTarget } from './api'

const REASONS = ['spam', 'harassment', 'dangerous', 'other'] as const satisfies readonly Reason[]
const NOTE_MAX = 500

/** Reports something to who manages the workspace, after saying who that is. */
export function ReportDialog({
  target,
  name,
  onClose,
  restoreFocus,
}: {
  target: ReportTarget
  /** Of a person. */
  name?: string
  onClose: () => void
  restoreFocus?: () => void
}) {
  const { t } = useTranslation('reports')
  const notify = useToast()
  const options = useReportOptions(target)
  const send = useSendReport()
  const [reason, setReason] = useState<Reason | ''>('')
  const [note, setNote] = useState('')
  const person = target.kind === 'person'
  const known = options.data

  function submit() {
    if (!reason || !known) return
    send.mutate(
      {
        kind: target.kind,
        target_id: target.id,
        workspace_id: target.workspaceId ?? null,
        reason,
        note: note.trim() || null,
        send_copy: known.needs_copy,
      },
      {
        onSuccess: () => {
          notify({ title: t('sent'), description: t('sentBody') })
          onClose()
        },
      },
    )
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        className="w-120"
        onCloseAutoFocus={(event) => {
          if (!restoreFocus) return
          event.preventDefault()
          restoreFocus()
        }}
      >
        <DialogHeader title={t(`titles.${target.kind}`, { name })} />
        {options.isPending ? (
          <DialogBody>
            <ListLoading rows={3} />
          </DialogBody>
        ) : options.isError ? (
          <DialogBody>
            <LoadError error={options.error} onRetry={() => void options.refetch()} />
          </DialogBody>
        ) : !options.data.reaches_someone ? (
          <>
            <DialogBody>
              <DialogDescription>{t(person ? 'nobodyPerson' : 'nobody')}</DialogDescription>
            </DialogBody>
            <DialogFooter>
              <Button onClick={onClose}>{t('close')}</Button>
            </DialogFooter>
          </>
        ) : (
          <form
            onSubmit={(event) => {
              event.preventDefault()
              submit()
            }}
          >
            <DialogBody className="space-y-4">
              <DialogDescription>
                {t(person || options.data.needs_copy ? 'leadPerson' : 'lead')}
              </DialogDescription>
              {options.data.needs_copy ? (
                <p className="rounded-md border border-border bg-subtle px-3 py-2.5 text-sm text-fg">
                  {t('copy')}
                </p>
              ) : null}
              {options.data.already_reported ? <p className="text-sm">{t('again')}</p> : null}
              <ChoiceList
                legend={t('reason')}
                choices={REASONS.map((value) => ({ value, label: t(`reasons.${value}`) }))}
                value={reason as Reason}
                onValueChange={setReason}
                className="text-fg"
              />
              <FormField label={t('note')} optional>
                <Textarea
                  rows={2}
                  maxLength={NOTE_MAX}
                  value={note}
                  onChange={(event) => setNote(event.target.value)}
                />
              </FormField>
              {send.isError ? <FormAlert>{errorMessage(send.error)}</FormAlert> : null}
            </DialogBody>
            <DialogFooter>
              <Button onClick={onClose}>{t('cancel')}</Button>
              <Button type="submit" variant="primary" disabled={!reason} loading={send.isPending}>
                {t(options.data.needs_copy ? 'sendCopy' : 'send')}
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}
