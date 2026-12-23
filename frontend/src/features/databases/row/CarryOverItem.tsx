import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FastForward } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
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
import { DropdownMenuItem } from '@/components/ui/DropdownMenu'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { useToast } from '@/lib/toast'

function useCarryOver(rowId: string) {
  return useQuery({
    queryKey: ['databases', 'carry-over', rowId] as const,
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/database-rows/{row_id}/carry-over', {
          params: { path: { row_id: rowId } },
        }),
      ),
    staleTime: 0,
  })
}

/** Offered on a row that tasks of another database link to, such as a sprint. */
export function CarryOverItem({ rowId, onOpen }: { rowId: string; onOpen: () => void }) {
  const { t } = useTranslation('databases')
  const carry = useCarryOver(rowId)
  if (!carry.data?.available) return null
  return (
    <DropdownMenuItem icon={<FastForward aria-hidden />} onSelect={onOpen}>
      {t('carry.action')}
    </DropdownMenuItem>
  )
}

/** Closes the row and moves its open tasks to the next one, new or chosen. */
export function CarryOverDialog({
  rowId,
  title,
  onClose,
}: {
  rowId: string
  title: string
  onClose: () => void
}) {
  const { t } = useTranslation('databases')
  const { t: common } = useTranslation()
  const queryClient = useQueryClient()
  const notify = useToast()
  const carry = useCarryOver(rowId).data
  const [into, setInto] = useState('')
  const close = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/database-rows/{row_id}/carry-over', {
          params: { path: { row_id: rowId } },
          body: { into_id: into || null },
        }),
      ),
    onSuccess: ({ carried }) => {
      // The row, its tasks and the new row are in databases of their own.
      void queryClient.invalidateQueries({ queryKey: ['databases'] })
      void queryClient.invalidateQueries({ queryKey: ['pages'] })
      notify({
        title: t('carry.done', { title: title || t('untitled') }),
        description: t('carry.moved', { count: carried }),
      })
      onClose()
    },
  })
  return (
    <Dialog open onOpenChange={(open) => !open && !close.isPending && onClose()}>
      <DialogContent className="w-110">
        <DialogHeader title={t('carry.title', { title: title || t('untitled') })} />
        <DialogBody className="grid gap-4">
          {close.isError ? <FormAlert>{errorMessage(close.error)}</FormAlert> : null}
          <DialogDescription>
            {t('carry.lead', { count: carry?.open_tasks ?? 0 })}
          </DialogDescription>
          <FormField label={t('carry.into')}>
            <Select value={into} onChange={(event) => setInto(event.target.value)}>
              <option value="">{t('carry.create', { title: carry?.next_title ?? '' })}</option>
              {carry?.targets.map((row) => (
                <option key={row.id} value={row.id}>
                  {row.title || t('untitled')}
                </option>
              ))}
            </Select>
          </FormField>
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="ghost">{common('ui.cancel')}</Button>
          </DialogClose>
          <Button
            variant="primary"
            disabled={!carry}
            loading={close.isPending}
            onClick={() => close.mutate()}
          >
            {t('carry.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
