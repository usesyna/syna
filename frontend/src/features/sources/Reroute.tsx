import { useMutation } from '@tanstack/react-query'
import { Info } from 'lucide-react'
import { useRef, useState } from 'react'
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

interface Refused {
  group: RerouteGroup
  reason: NonNullable<ReturnType<typeof moveErrorKey>>
}

function RerouteDialog({ plan: current, onClose }: { plan: ReroutePlan; onClose: () => void }) {
  const { t } = useTranslation('sources')
  const { t: tMemories } = useTranslation('memories')
  const { t: common } = useTranslation()
  const notify = useToast()
  const move = useMoveImportedItems()
  const [result, setResult] = useState<{ moved: number; refused: Refused[] } | null>(null)
  // The groups already moved or refused, and how many items moved: a retry after a
  // failure goes on with the others of the plan confirmed.
  const done = useRef({ groups: new Set<string>(), moved: 0, refused: [] as Refused[] })
  // One move per group, each with its own checks and audit entry; what moved stays moved,
  // and a group the move refuses stays where it is without stopping the others.
  const run = useMutation({
    mutationFn: async (confirmed: ReroutePlan) => {
      const refused = done.current.refused
      for (const group of confirmed.groups) {
        if (done.current.groups.has(groupKey(group))) continue
        try {
          const moved = await move.mutateAsync({
            scope: {
              projectId: group.source_project_id,
              selection: { item_ids: group.item_ids, level_rank: group.level_rank },
            },
            targetId: group.target_project_id,
          })
          done.current.groups.add(groupKey(group))
          done.current.moved += moved.moved
        } catch (error) {
          const reason = moveErrorKey(error)
          if (!reason) throw error
          done.current.groups.add(groupKey(group))
          refused.push({ group, reason })
        }
      }
      return { moved: done.current.moved, refused: [...refused] }
    },
    onSuccess: (outcome) => {
      if (outcome.refused.length) {
        setResult(outcome)
        return
      }
      notify({ title: t('reroute.done', { count: outcome.moved }) })
      onClose()
    },
  })
  // The plan as it is until confirmed, then as it was confirmed: each move changes the
  // next plan, not this dialog.
  const plan = run.variables ?? current
  const count = moving(plan)
  return (
    <Dialog
      open
      onOpenChange={(value) => {
        if (!value && !run.isPending) onClose()
      }}
    >
      <DialogContent className="w-120">
        <DialogHeader title={t('reroute.title')} />
        <DialogBody>
          {result ? (
            <>
              <DialogDescription>{t('reroute.partial', { count: result.moved })}</DialogDescription>
              <ul className="mt-3 border-t border-border">
                {result.refused.map(({ group, reason }) => (
                  <GroupRow
                    key={groupKey(group)}
                    group={group}
                    reason={tMemories(`move.errors.${reason}`)}
                  />
                ))}
              </ul>
            </>
          ) : (
            <>
              <DialogDescription>{t('reroute.lead')}</DialogDescription>
              <ul className="mt-3 border-t border-border">
                {plan.groups.map((group) => (
                  <GroupRow key={groupKey(group)} group={group} />
                ))}
              </ul>
              <div className="mt-3 grid gap-1 text-xs text-fg-subtle">
                {plan.more ? <p>{t('reroute.more', { count: plan.more })}</p> : null}
                {plan.elsewhere ? <p>{t('reroute.elsewhere', { count: plan.elsewhere })}</p> : null}
                {plan.kept ? <p>{t('reroute.kept', { count: plan.kept })}</p> : null}
              </div>
              <p className="mt-3 text-sm text-fg-muted">{t('reroute.confirmBody', { count })}</p>
            </>
          )}
          {run.error ? <FormAlert>{errorMessage(run.error)}</FormAlert> : null}
        </DialogBody>
        <DialogFooter>
          {result ? (
            <DialogClose asChild>
              <Button variant="primary">{common('ui.close')}</Button>
            </DialogClose>
          ) : (
            <>
              <DialogClose asChild>
                <Button disabled={run.isPending}>{common('ui.cancel')}</Button>
              </DialogClose>
              <Button variant="primary" loading={run.isPending} onClick={() => run.mutate(plan)}>
                {t('reroute.confirm')}
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

const groupKey = (group: RerouteGroup) =>
  `${group.source_project_id}:${group.target_project_id}:${group.level_rank}`

function GroupRow({ group, reason }: { group: RerouteGroup; reason?: string }) {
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
      {reason ? <span className="text-xs text-danger-text">{reason}</span> : null}
    </li>
  )
}
