import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useLevels } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LevelTag } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { DotSeparator } from '@/components/ui/Citation'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { fullDate, shortDate, timeAgo } from '@/features/pages/time'
import { useToast } from '@/lib/toast'
import { usePurgeWhiteboard, useRestoreWhiteboard } from '../api'
import type { TrashedWhiteboard } from '../api'
import { BoardIcon } from '../BoardIcon'
import { whiteboardPaths } from '../paths'

/** A whiteboard in the trash of its project, next to the pages: restore it, or delete it for good. */
export function WhiteboardTrashRow({
  workspace,
  project,
  board,
  canPurge,
  onPurge,
}: {
  workspace: Workspace
  project: Project
  board: TrashedWhiteboard
  canPurge: boolean
  onPurge: () => void
}) {
  const { t, i18n } = useTranslation('whiteboards')
  const { t: tPages } = useTranslation('pages')
  const notify = useToast()
  const navigate = useNavigate()
  const levels = useLevels(workspace.id)
  const restore = useRestoreWhiteboard()
  const title = board.title || t('untitled')
  const level = levels.data?.find((item) => item.rank === board.level_rank)
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-border py-3 last:border-b-0">
      <BoardIcon icon={board.icon} className="text-fg-subtle" />
      <div className="grid min-w-0 flex-1 basis-60 gap-0.5">
        <span className="flex min-w-0 items-center gap-2">
          <span className={board.title ? 'truncate font-semibold' : 'truncate text-fg-subtle'}>
            {title}
          </span>
          <span className="text-xs whitespace-nowrap text-fg-subtle">{t('kind')}</span>
          {level && workspace.kind !== 'personal' ? <LevelTag level={level} /> : null}
        </span>
        <span className="text-xs text-fg-subtle">
          <span title={fullDate(board.trashed_at, i18n.language)}>
            {tPages('trash.trashedAgo', { time: timeAgo(board.trashed_at, i18n.language) })}
          </span>
          <DotSeparator className="mx-1.5 align-middle" />
          <span title={fullDate(board.purge_at, i18n.language)}>
            {tPages('trash.purgedOn', { date: shortDate(board.purge_at, i18n.language) })}
          </span>
        </span>
      </div>
      <div className="flex gap-2">
        <Button
          size="sm"
          loading={restore.isPending}
          aria-label={tPages('trash.restoreLabel', { title })}
          onClick={() =>
            restore.mutate(board.id, {
              onSuccess: () =>
                notify({
                  title: t('trash.restored', { title }),
                  action: {
                    label: t('trash.open'),
                    onClick: () =>
                      void navigate(whiteboardPaths.board(workspace.slug, project.slug, board.id)),
                  },
                }),
              onError: (error) =>
                notify({
                  tone: 'error',
                  title: t('trash.restoreFailed'),
                  description: errorMessage(error),
                }),
            })
          }
        >
          {tPages('trash.restore')}
        </Button>
        {canPurge ? (
          <Button
            size="sm"
            variant="ghost"
            aria-label={tPages('trash.purgeLabel', { title })}
            onClick={onPurge}
            className="text-danger-text hover:not-disabled:text-danger-text"
          >
            {tPages('trash.purge')}
          </Button>
        ) : null}
      </div>
    </li>
  )
}

/** Deleting a whiteboard for good, with its images, once its meaning is read. */
export function PurgeWhiteboardDialog({
  board,
  onClose,
}: {
  board: TrashedWhiteboard
  onClose: () => void
}) {
  const { t } = useTranslation('whiteboards')
  const notify = useToast()
  const purge = usePurgeWhiteboard()
  const title = board.title || t('untitled')
  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent>
        <DialogHeader title={t('purge.title', { title })} />
        <DialogBody>
          <DialogDescription>{t('purge.body')}</DialogDescription>
          <p>{t('purge.final')}</p>
          {purge.isError ? <FormAlert>{errorMessage(purge.error)}</FormAlert> : null}
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button>{t('purge.cancel')}</Button>
          </DialogClose>
          <Button
            variant="destructive"
            loading={purge.isPending}
            onClick={() =>
              purge.mutate(board.id, {
                onSuccess: () => {
                  notify({ title: t('purge.done', { title }) })
                  onClose()
                },
              })
            }
          >
            {t('purge.submit')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
