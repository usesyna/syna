import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useLevels } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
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
import { Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { useAudience, useInvalidateMemory } from './api'
import type { MemoryItem } from './api'

interface LevelDialogProps {
  item: MemoryItem
  open: boolean
  onOpenChange: (open: boolean) => void
}

/**
 * Changes the level of an item after showing who gains or loses access.
 * Lowering widens the audience, so it needs an explicit confirmation.
 */
export function LevelDialog({ item, open, onOpenChange }: LevelDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-120">
        {open ? <LevelForm item={item} onDone={() => onOpenChange(false)} /> : null}
      </DialogContent>
    </Dialog>
  )
}

function LevelForm({ item, onDone }: { item: MemoryItem; onDone: () => void }) {
  const { t } = useTranslation('memories')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const notify = useToast()
  const invalidate = useInvalidateMemory()
  const levels = useLevels(workspace.id)
  const [target, setTarget] = useState<number>(item.level_rank)
  const [confirmed, setConfirmed] = useState(false)

  // Nobody can assign a level above their own clearance.
  const allowed = (levels.data ?? []).filter(
    (level) => level.rank <= workspace.clearance_rank || level.rank === item.level_rank,
  )
  const nameOf = (rank: number) => {
    const level = levels.data?.find((entry) => entry.rank === rank)
    return level ? levelName(level, tCommon) : String(rank)
  }
  const changed = target !== item.level_rank
  const lowering = target < item.level_rank
  const preview = useAudience(item.id, target, changed)

  const save = useMutation({
    mutationFn: () =>
      unwrap(
        api.PUT('/api/v1/memory/items/{item_id}/level', {
          params: { path: { item_id: item.id } },
          body: { level_rank: target, lowering },
        }),
      ),
    onSuccess: async () => {
      await invalidate()
      notify({ title: t('level.saved', { level: nameOf(target) }) })
      onDone()
    },
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!changed || (lowering && !confirmed)) return
    save.mutate()
  }

  const audience = preview.data
  return (
    <form onSubmit={submit}>
      <DialogHeader title={t('level.title')} />
      <DialogBody className="space-y-4">
        <DialogDescription>{t('level.lead', { level: nameOf(item.level_rank) })}</DialogDescription>
        <FormField label={tCommon('levels.label')}>
          {levels.isPending ? (
            <Skeleton className="h-(--control-md)" />
          ) : (
            <Select
              autoFocus
              value={target}
              onChange={(event) => {
                setTarget(Number(event.target.value))
                setConfirmed(false)
              }}
            >
              {allowed.map((level) => (
                <option key={level.id} value={level.rank}>
                  {levelName(level, tCommon)}
                  {level.rank === item.level_rank ? ` ${t('level.current')}` : ''}
                </option>
              ))}
            </Select>
          )}
        </FormField>

        {changed ? (
          <div
            aria-live="polite"
            className="rounded-md border border-border bg-subtle px-3 py-2.5 text-sm text-fg"
          >
            {preview.isPending ? (
              <Skeleton className="w-2/3" />
            ) : preview.isError ? (
              <span className="text-danger-text">{errorMessage(preview.error)}</span>
            ) : audience ? (
              <>
                <p className="font-semibold">
                  {audience.gained > 0
                    ? t('level.gain', { count: audience.gained })
                    : audience.gained < 0
                      ? t('level.lose', { count: -audience.gained })
                      : t('level.same')}
                </p>
                <p className="mt-0.5 text-fg-muted">
                  {t('level.counts', { before: audience.before, after: audience.after })}
                </p>
              </>
            ) : null}
          </div>
        ) : null}

        {changed && lowering ? (
          <Checkbox
            checked={confirmed}
            onCheckedChange={(value) => setConfirmed(value === true)}
            label={t('level.confirm', { level: nameOf(target) })}
          />
        ) : null}
        {save.isError ? <FormAlert>{errorMessage(save.error)}</FormAlert> : null}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{tCommon('ui.cancel')}</Button>
        </DialogClose>
        <Button
          type="submit"
          variant="primary"
          loading={save.isPending}
          disabled={!changed || (lowering && !confirmed)}
        >
          {lowering ? t('level.lower') : t('level.raise')}
        </Button>
      </DialogFooter>
    </form>
  )
}
