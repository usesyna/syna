import { useMutation } from '@tanstack/react-query'
import { Info } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useLevels, useProjects } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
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
import { iconSm } from '@/components/ui/icon'
import { useMoveImportedItems } from '@/features/memories/api'
import { moveErrorKey } from '@/features/memories/MoveImportsAction'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { useReroutePlan } from './api'
import type { Connection, ReroutePlan, RerouteGroup } from './api'

function moving(plan: ReroutePlan | undefined): number {
  return (plan?.groups ?? []).reduce((sum, group) => sum + group.item_ids.length, 0)
}

/**
 * Under the rules: changing them applies to what comes next, and what was imported may be
 * re-routed within its workspace, with the move of imports.
 */
export function RerouteNote({ connection }: { connection: Connection }) {
  const { t } = useTranslation('sources')
  const plan = useReroutePlan(connection.id, true)
  const [open, setOpen] = useState(false)
  const count = moving(plan.data)
  return (
    <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
      <p className="flex min-w-0 flex-1 basis-60 items-start gap-2 text-fg-muted">
        <Info aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0 text-fg-subtle')} />
        <span aria-live="polite">{count ? t('reroute.offer', { count }) : t('reroute.note')}</span>
      </p>
      {count && plan.data ? (
        <Button size="sm" onClick={() => setOpen(true)}>
          {t('reroute.review')}
        </Button>
      ) : null}
      {open && plan.data ? <RerouteDialog plan={plan.data} onClose={() => setOpen(false)} /> : null}
    </div>
  )
}

function RerouteDialog({ plan, onClose }: { plan: ReroutePlan; onClose: () => void }) {
  const { t } = useTranslation('sources')
  const { t: tMemories } = useTranslation('memories')
  const { t: common } = useTranslation()
  const notify = useToast()
  const move = useMoveImportedItems()
  const [confirming, setConfirming] = useState(false)
  const count = moving(plan)
  // One move per group, each with its own checks and audit entry; what moved stays moved.
  const run = useMutation({
    mutationFn: async () => {
      let moved = 0
      for (const group of plan.groups) {
        const done = await move.mutateAsync({
          scope: {
            projectId: group.source_project_id,
            selection: { item_ids: group.item_ids, level_rank: group.level_rank },
          },
          targetId: group.target_project_id,
        })
        moved += done.moved
      }
      return moved
    },
    onSuccess: (moved) => {
      notify({ title: t('reroute.done', { count: moved }) })
      onClose()
    },
  })
  const code = moveErrorKey(run.error)
  return (
    <Dialog
      open
      onOpenChange={(value) => {
        if (!value && !run.isPending) onClose()
      }}
    >
      <DialogContent className="w-120">
        <DialogHeader title={confirming ? t('reroute.confirmTitle') : t('reroute.title')} />
        <DialogBody>
          {confirming ? (
            <DialogDescription>{t('reroute.confirmBody', { count })}</DialogDescription>
          ) : (
            <>
              <DialogDescription>{t('reroute.lead')}</DialogDescription>
              <ul className="mt-3 border-t border-border">
                {plan.groups.map((group) => (
                  <GroupRow
                    key={`${group.source_project_id}:${group.target_project_id}:${group.level_rank}`}
                    group={group}
                  />
                ))}
              </ul>
              <div className="mt-3 grid gap-1 text-xs text-fg-subtle">
                {plan.more ? <p>{t('reroute.more', { count: plan.more })}</p> : null}
                {plan.elsewhere ? <p>{t('reroute.elsewhere', { count: plan.elsewhere })}</p> : null}
                {plan.kept ? <p>{t('reroute.kept', { count: plan.kept })}</p> : null}
              </div>
            </>
          )}
          {run.error ? (
            <FormAlert>
              {code ? tMemories(`move.errors.${code}`) : errorMessage(run.error)}
            </FormAlert>
          ) : null}
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button disabled={run.isPending}>{common('ui.cancel')}</Button>
          </DialogClose>
          <Button
            variant="primary"
            loading={run.isPending}
            onClick={() => (confirming ? run.mutate() : setConfirming(true))}
          >
            {confirming ? t('reroute.confirm') : t('reroute.continue')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function GroupRow({ group }: { group: RerouteGroup }) {
  const { t } = useTranslation('sources')
  const { t: tCommon } = useTranslation()
  const projects = useProjects(group.workspace_id).data ?? []
  const level = useLevels(group.workspace_id).data?.find((item) => item.rank === group.level_rank)
  const name = (id: string) => projects.find((item) => item.id === id)?.name ?? '…'
  return (
    <li className="grid gap-0.5 border-b border-border py-2.5 text-sm">
      <span>
        {t('reroute.group', {
          count: group.item_ids.length,
          from: name(group.source_project_id),
          to: name(group.target_project_id),
          level: level ? levelName(level, tCommon) : group.level_rank,
        })}
      </span>
      {group.examples.length ? (
        <span className="truncate text-xs text-fg-subtle">{group.examples.join(', ')}</span>
      ) : null}
    </li>
  )
}
