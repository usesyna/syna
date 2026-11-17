import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { MoveAudience } from '@/components/AudienceGain'
import { errorMessage } from '@/api/errors'
import { useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { FormAlert } from '@/components/FormAlert'
import { Avatar } from '@/components/ui/Avatar'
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
import { Skeleton } from '@/components/ui/Skeleton'
import { wideningOf } from '@/features/pages/api'
import { canEditIn } from '@/features/pages/roles'
import { useToast } from '@/lib/toast'
import { useMoveWhiteboard, useWhiteboardMovePreview } from './api'

/** Choose the project a whiteboard goes to. */
export function MoveWhiteboardDialog({
  workspace,
  project,
  board,
  onClose,
}: {
  workspace: Workspace
  /** The project the whiteboard is in now. */
  project: Project
  board: { id: string; title: string }
  onClose: () => void
}) {
  const { t } = useTranslation('whiteboards')
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const projects = useProjects(workspace.id)
  const move = useMoveWhiteboard()
  const [choice, setChoice] = useState(project.id)
  const title = board.title || t('untitled')
  const targets = (projects.data ?? []).filter(canEditIn)
  const destination = targets.find((target) => target.id === choice)

  const crossing = destination !== undefined && destination.id !== project.id
  // Across projects the dry run says who gains access before anything moves.
  const preview = useWhiteboardMovePreview(board.id, crossing ? destination.id : null)
  // A refusal at the last moment carries the fresh change: it replaces what was shown.
  const refused = wideningOf(move.error)
  const change = refused ?? preview.data?.move_change

  function submit() {
    if (!destination) return
    move.mutate(
      {
        whiteboardId: board.id,
        projectId: destination.id,
        // The person read who gains access; a change since then asks again.
        confirmWidening: Boolean(change?.widening),
      },
      {
        onSuccess: () => {
          notify({ title: t('move.moved', { title, destination: destination.name }) })
          onClose()
        },
      },
    )
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-120 flex-col">
        <DialogHeader title={t('move.title', { title })} />
        <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
          <DialogDescription>{t('move.lead')}</DialogDescription>
          {move.isError && refused === null ? (
            <FormAlert>{errorMessage(move.error)}</FormAlert>
          ) : null}
          {projects.isPending ? (
            <Skeleton className="h-24" />
          ) : (
            <ChoiceList<string>
              legend={t('move.destination')}
              value={choice}
              onValueChange={setChoice}
              choices={targets.map((target) => ({
                value: target.id,
                label: (
                  <span className="inline-flex items-center gap-2">
                    <Avatar name={target.name} size="xs" shape="square" decorative />
                    {target.name}
                    {target.id === project.id ? (
                      <span className="text-xs font-normal text-fg-subtle">
                        {t('move.current')}
                      </span>
                    ) : null}
                  </span>
                ),
              }))}
            />
          )}
          {crossing ? (
            <MoveAudience
              workspaceId={workspace.id}
              change={change}
              what={tCommon('widening.thisBoard')}
              loading={preview.isPending}
              error={preview.error}
            />
          ) : null}
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button>{t('move.cancel')}</Button>
          </DialogClose>
          <Button
            variant="primary"
            onClick={submit}
            loading={move.isPending}
            disabled={choice === project.id || !destination || (crossing && preview.isPending)}
          >
            {change?.widening ? tCommon('widening.confirmMove') : t('move.submit')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
