import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import type { Project, Workspace } from '@/api/hooks'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { useCreateWhiteboard, useRestoreWhiteboard, useTrashWhiteboard } from './api'
import { whiteboardIdIn, whiteboardPaths } from './paths'

/** Starts a whiteboard in any project of the workspace and opens it, title first. */
export function useWhiteboardCreator(workspace: Workspace | undefined) {
  const { t } = useTranslation('whiteboards')
  const navigate = useNavigate()
  const notify = useToast()
  const create = useCreateWhiteboard()
  const start = (project: Project, parentPageId: string | null = null) => {
    const origin = window.location.pathname
    // A project refresh can remount the caller while the creation is in flight.
    void create.mutateAsync({ projectId: project.id, parentPageId }).then(
      (board) => {
        if (!workspace || window.location.pathname !== origin) return
        void navigate(whiteboardPaths.board(workspace.slug, project.slug, board.id), {
          state: { created: true },
        })
      },
      (error: unknown) =>
        notify({ tone: 'error', title: t('create.failed'), description: errorMessage(error) }),
    )
  }
  return { start, creating: create.isPending }
}

/** Creating whiteboards and moving them to the trash, from the tree, the board or the project. */
export function useWhiteboardActions(workspace: Workspace, project: Project) {
  const { t } = useTranslation('whiteboards')
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const notify = useToast()
  const creator = useWhiteboardCreator(workspace)
  const trash = useTrashWhiteboard()
  const restore = useRestoreWhiteboard()

  const open = (whiteboardId: string, state?: { created: boolean }) =>
    navigate(whiteboardPaths.board(workspace.slug, project.slug, whiteboardId), { state })

  /** A whiteboard at the top level of the project, or nested under a page. */
  const createWhiteboard = (parentPageId: string | null = null) =>
    creator.start(project, parentPageId)

  function trashWhiteboard(board: { id: string; title: string }) {
    const leaving = whiteboardIdIn(pathname) === board.id
    const title = board.title || t('untitled')
    // The access refresh can remove the board's view before the request returns.
    void trash.mutateAsync(board.id).then(
      () => {
        if (leaving && window.location.pathname === pathname)
          void navigate(paths.project(workspace.slug, project.slug))
        notify({
          title: t('trash.moved', { title }),
          description: t('trash.movedHelp'),
          action: {
            label: t('trash.undo'),
            // The board that asked may be gone by now: wait on the promise, not on callbacks.
            onClick: () =>
              void restore.mutateAsync(board.id).then(
                () => {
                  notify({ title: t('trash.restored', { title }) })
                  if (leaving) void open(board.id)
                },
                (error: unknown) =>
                  notify({
                    tone: 'error',
                    title: t('trash.restoreFailed'),
                    description: errorMessage(error),
                  }),
              ),
          },
        })
      },
      (error: unknown) =>
        notify({ tone: 'error', title: t('trash.failed'), description: errorMessage(error) }),
    )
  }

  return { createWhiteboard, creating: creator.creating, trashWhiteboard, openWhiteboard: open }
}
