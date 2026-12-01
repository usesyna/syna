import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useProjects } from '@/api/hooks'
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
import { useToast } from '@/lib/toast'
import { useMoveImportedItems } from './api'
import type { MoveScope } from './api'

type Props = {
  /** Imports move only between the projects of one workspace. */
  workspaceId: string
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
  'memory.move_workspace': 'workspace',
  'memory.move_removing': 'removing',
} as const

/** The key under ``move.errors`` of a refused move, when it has one. */
export function moveErrorKey(error: unknown) {
  return isApiError(error) ? errors[error.code as keyof typeof errors] : undefined
}

function MoveDialog({
  workspaceId,
  scope,
  summary,
  close,
  onMoved,
  move,
}: Props & { close: () => void; move: ReturnType<typeof useMoveImportedItems> }) {
  const { t } = useTranslation('memories')
  const { t: common } = useTranslation()
  const projects = useProjects(workspaceId)
  const targets = (projects.data ?? []).filter(
    (p) => (!('projectId' in scope) || p.id !== scope.projectId) && canEditIn(p),
  )
  const [targetId, setTargetId] = useState('')
  const [confirming, setConfirming] = useState(false)
  const target = targets.find((p) => p.id === targetId)
  const notify = useToast()
  const error = move.error ?? projects.error
  const code = moveErrorKey(error)
  return (
    <DialogContent className="w-120">
      <DialogHeader title={confirming ? t('move.confirmTitle') : t('move.action')} />
      <DialogBody>
        <DialogDescription>{summary}</DialogDescription>
        {confirming && target ? (
          <p className="mt-3 text-sm text-fg-muted">
            {t('move.confirmBody', { project: target.name })}
          </p>
        ) : (
          <FormField className="mt-3" label={t('move.destination')}>
            <Select value={targetId} onChange={(event) => setTargetId(event.target.value)}>
              <option value="">
                {t(
                  projects.isPending
                    ? 'move.loading'
                    : targets.length
                      ? 'move.choose'
                      : 'move.noTargets',
                )}
              </option>
              {targets.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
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
