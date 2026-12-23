import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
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
import { useDatabaseContext } from '../context'
import type { Row } from '../model/types'

/** How many rows are merged at a time, the one kept included. */
export const MAX_MERGE = 21

/** Chooses which of the selected duplicates stays; the others go to the trash. */
export function MergeDialog({
  rows,
  onClose,
  onMerged,
}: {
  rows: Row[]
  onClose: () => void
  onMerged: () => void
}) {
  const { t } = useTranslation('databases')
  const { t: common } = useTranslation()
  const { actions } = useDatabaseContext()
  const [keepId, setKeepId] = useState(rows[0]!.id)
  const merge = useMutation({
    mutationFn: () =>
      actions.mergeRows(
        rows.find((row) => row.id === keepId)!,
        rows.filter((row) => row.id !== keepId),
      ),
    onSuccess: onMerged,
  })
  return (
    <Dialog open onOpenChange={(open) => !open && !merge.isPending && onClose()}>
      <DialogContent className="w-110">
        <DialogHeader title={t('merge.title')} />
        <DialogBody className="grid gap-4">
          {merge.isError ? <FormAlert>{errorMessage(merge.error)}</FormAlert> : null}
          <DialogDescription>{t('merge.lead')}</DialogDescription>
          <fieldset
            aria-label={t('merge.keep')}
            className="max-h-72 divide-y divide-border overflow-y-auto rounded-md border border-border"
          >
            {rows.map((row) => (
              <label
                key={row.id}
                className="flex min-h-10 cursor-pointer items-center gap-2.5 px-3 py-2 text-fg hover:bg-glass-accent"
              >
                <input
                  type="radio"
                  name="keep"
                  className="accent-accent"
                  checked={row.id === keepId}
                  onChange={() => setKeepId(row.id)}
                />
                <span className="min-w-0 truncate">{row.title || t('untitled')}</span>
              </label>
            ))}
          </fieldset>
          <p className="text-sm text-fg-muted">{t('merge.help')}</p>
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="ghost">{common('ui.cancel')}</Button>
          </DialogClose>
          <Button variant="primary" loading={merge.isPending} onClick={() => merge.mutate()}>
            {t('merge.confirm', { count: rows.length })}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
