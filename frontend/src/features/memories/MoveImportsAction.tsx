import { useQueries } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { projectQuery, useProjectNames, useWorkspaces } from '@/api/hooks'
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
  DialogTrigger,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { canEditIn } from '@/features/pages/roles'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { useToast } from '@/lib/toast'
import { useMoveImportedItems } from './api'
import type { MoveScope } from './api'

type Props = {
  scope: MoveScope
  summary: string
  disabled?: boolean
  onMoved?: () => void
}

export function MoveImportsAction(props: Props) {
  const { t } = useTranslation('memories')
  const [open, setOpen] = useState(false)
  const move = useMoveImportedItems()
  return (
    <Dialog
      open={open}
      onOpenChange={(value) => {
        if (!move.isPending) {
          move.reset()
          setOpen(value)
        }
      }}
    >
      <DialogTrigger asChild>
        <Button size="sm" disabled={props.disabled}>
          {t('move.action')}
        </Button>
      </DialogTrigger>
      {open && <MoveDialog {...props} move={move} close={() => setOpen(false)} />}
    </Dialog>
  )
}

const errors = {
  'memory.move_dependency': 'dependency',
  'memory.move_parent': 'parent',
  'memory.move_access': 'access',
  'memory.move_private': 'private',
  'memory.move_level': 'level',
  'memory.move_evidence': 'evidence',
  'memory.move_duplicate': 'duplicate',
  'memory.move_changed': 'changed',
  'memory.move_self': 'self',
} as const

function MoveDialog({
  scope,
  summary,
  close,
  onMoved,
  move,
}: Props & { close: () => void; move: ReturnType<typeof useMoveImportedItems> }) {
  const { t } = useTranslation('memories')
  const { t: common } = useTranslation()
  const workspaces = useWorkspaces().filter((workspace) => workspace.role !== 'guest')
  const label = useWorkspaceLabel()
  const names = useProjectNames()
  const projects = useQueries({
    queries: workspaces.map((ws) => ({ ...projectQuery(ws.id), select: names })),
  })
  const groups = workspaces.map((workspace, index) => ({
    name: label(workspace),
    id: workspace.id,
    projects: (projects[index]?.data ?? []).filter(
      (p) => (!('projectId' in scope) || p.id !== scope.projectId) && canEditIn(p),
    ),
  }))
  const [targetId, setTargetId] = useState('')
  const [confirming, setConfirming] = useState(false)
  const group = groups.find((g) => g.projects.some((p) => p.id === targetId))
  const target = group?.projects.find((p) => p.id === targetId)
  const notify = useToast()
  const error = move.error ?? projects.find((query) => query.error)?.error
  const code = isApiError(error) ? errors[error.code as keyof typeof errors] : undefined
  return (
    <DialogContent className="w-120">
      <DialogHeader title={confirming ? t('move.confirmTitle') : t('move.action')} />
      <DialogBody>
        <DialogDescription>{summary}</DialogDescription>
        {confirming && target ? (
          <p className="mt-3 text-sm text-fg-muted">
            {t('move.confirmBody', { project: target.name, workspace: group?.name })}
          </p>
        ) : (
          <FormField className="mt-3" label={t('move.destination')}>
            <Select value={targetId} onChange={(event) => setTargetId(event.target.value)}>
              <option value="">
                {t(
                  projects.some((q) => q.isPending)
                    ? 'move.loading'
                    : groups.some((g) => g.projects.length)
                      ? 'move.choose'
                      : 'move.noTargets',
                )}
              </option>
              {groups
                .filter((g) => g.projects.length)
                .map((g) => (
                  <optgroup key={g.id} label={g.name}>
                    {g.projects.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </optgroup>
                ))}
            </Select>
          </FormField>
        )}
        {error && <FormAlert>{code ? t(`move.errors.${code}`) : errorMessage(error)}</FormAlert>}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button disabled={move.isPending}>{common('ui.cancel')}</Button>
        </DialogClose>
        <Button
          variant="primary"
          disabled={!target}
          loading={move.isPending}
          onClick={() => {
            if (!target) return
            if (!confirming) {
              setConfirming(true)
              return
            }
            move.mutate(
              { scope, targetId },
              {
                onSuccess: ({ moved }) => {
                  notify({ title: t('move.done', { count: moved }) })
                  close()
                  onMoved?.()
                },
              },
            )
          }}
        >
          {t(confirming ? 'move.confirm' : 'move.continue')}
        </Button>
      </DialogFooter>
    </DialogContent>
  )
}
