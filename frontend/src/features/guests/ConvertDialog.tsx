import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useLevels } from '@/api/hooks'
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
import { Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { useToast } from '@/lib/toast'
import { useConversionPreview, useConvertGuest } from './api'

type Role = 'admin' | 'editor' | 'viewer'

/** Turns a guest into a member: pick a role and a clearance, read what it gives, then confirm. */
export function ConvertDialog({
  workspaceId,
  userId,
  name,
  onClose,
}: {
  workspaceId: string
  userId: string
  name: string
  onClose: () => void
}) {
  const { t } = useTranslation('guests')
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const levels = useLevels(workspaceId)
  const [role, setRole] = useState<Role>('viewer')
  const [rank, setRank] = useState<number | null>(null)
  // Until chosen, the lowest level: the person gains the least.
  const ordered = [...(levels.data ?? [])].sort((a, b) => a.rank - b.rank)
  const clearance = rank ?? ordered[0]?.rank ?? null
  const preview = useConversionPreview(workspaceId, userId, role, clearance)
  const convert = useConvertGuest(workspaceId, userId)
  const level = ordered.find((item) => item.rank === clearance)

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="w-120">
        <DialogHeader title={t('convert.title', { name })} />
        <DialogBody className="grid gap-4">
          <p className="text-sm text-fg-muted">{t('convert.lead')}</p>
          {convert.isError ? <FormAlert>{errorMessage(convert.error)}</FormAlert> : null}
          <div className="grid grid-cols-2 gap-3">
            <FormField label={t('convert.role')}>
              <Select value={role} onChange={(event) => setRole(event.target.value as Role)}>
                {(['viewer', 'editor', 'admin'] as const).map((value) => (
                  <option key={value} value={value}>
                    {tCommon(`roles.${value}`)}
                  </option>
                ))}
              </Select>
            </FormField>
            <FormField label={t('convert.clearance')}>
              <Select
                value={clearance ?? ''}
                onChange={(event) => setRank(Number(event.target.value))}
              >
                {ordered.map((item) => (
                  <option key={item.rank} value={item.rank}>
                    {item.name}
                  </option>
                ))}
              </Select>
            </FormField>
          </div>
          <div aria-live="polite" className="rounded-md bg-subtle px-3 py-2.5 text-sm">
            {preview.isPending || levels.isPending ? (
              <>
                <span className="sr-only">{t('convert.loading')}</span>
                <Skeleton className="w-3/4" />
              </>
            ) : preview.isError ? (
              <span className="text-danger-text">{errorMessage(preview.error)}</span>
            ) : (
              <div className="grid gap-1.5">
                <p>
                  {t('convert.preview', {
                    role: tCommon(`roles.${preview.data.role}`).toLowerCase(),
                    level: level?.name ?? '',
                    channels: preview.data.channels,
                    pages: preview.data.pages,
                    projects: preview.data.projects.length,
                  })}
                </p>
                {preview.data.projects.length ? (
                  <p className="text-fg-muted">
                    {preview.data.projects.map((project) => project.name).join(', ')}
                  </p>
                ) : null}
              </div>
            )}
          </div>
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button>{t('invite.cancel')}</Button>
          </DialogClose>
          <Button
            variant="primary"
            disabled={!preview.data || clearance === null}
            loading={convert.isPending}
            onClick={() =>
              clearance !== null &&
              convert.mutate(
                { role, clearance_rank: clearance },
                {
                  onSuccess: () => {
                    notify({ title: t('convert.done', { name }) })
                    onClose()
                  },
                },
              )
            }
          >
            {t('convert.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
