import { Ellipsis, FolderInput, PencilLine, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Project, Workspace } from '@/api/hooks'
import { IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { ghostOnCanvas, hoverActions, rowClasses } from '@/features/pages/tree/ProjectPageTree'
import { canEditIn } from '@/features/pages/roles'
import { FavouriteMenuItem, useFavouriteControls } from '@/features/sidebar/FavouriteControls'
import { cn } from '@/lib/cn'
import { startDragging, stopDragging } from '@/features/pages/tree/ProjectPageTree'
import { useWhiteboards } from '../api'
import type { Whiteboard } from '../api'
import { BoardIcon } from '../BoardIcon'
import { MoveWhiteboardDialog } from '../MoveWhiteboardDialog'
import { whiteboardIdIn, whiteboardPaths } from '../paths'
import { useWhiteboardActions } from '../useWhiteboardActions'
import { BoardRenameField } from './BoardRenameField'

// Same indent as the pages at the top of the project.
const INDENT = 26

/** The whiteboards of a project in the sidebar, under its pages. Nothing while there are none. */
export function WhiteboardRows({
  workspace,
  project,
  pathname,
}: {
  workspace: Workspace
  project: Project
  pathname: string
}) {
  const { t } = useTranslation('whiteboards')
  const boards = useWhiteboards(project.id)
  const actions = useWhiteboardActions(workspace, project)
  const [moving, setMoving] = useState<Whiteboard | null>(null)
  const activeId = whiteboardIdIn(pathname)
  const canEdit = canEditIn(project)
  // Those nested under a page are listed in the tree under their page.
  const topLevel = boards.data?.filter((board) => !board.parent_page_id)
  if (!topLevel?.length) return null
  // In the order they were made: rows do not jump around while someone draws.
  const sorted = [...topLevel].sort((a, b) => a.created_at.localeCompare(b.created_at))
  return (
    <div role="group" aria-label={t('tree.label', { project: project.name })}>
      {sorted.map((board) => (
        <BoardRow
          key={board.id}
          workspace={workspace}
          project={project}
          board={board}
          active={board.id === activeId}
          canEdit={canEdit}
          onMove={() => setMoving(board)}
          onTrash={() => actions.trashWhiteboard(board)}
        />
      ))}
      {moving ? (
        <MoveWhiteboardDialog
          workspace={workspace}
          project={project}
          board={moving}
          onClose={() => setMoving(null)}
        />
      ) : null}
    </div>
  )
}

function BoardRow({
  workspace,
  project,
  board,
  active,
  canEdit,
  onMove,
  onTrash,
}: {
  workspace: Workspace
  project: Project
  board: Whiteboard
  active: boolean
  canEdit: boolean
  onMove: () => void
  onTrash: () => void
}) {
  const { t } = useTranslation('whiteboards')
  const [renaming, setRenaming] = useState(false)
  const favourites = useFavouriteControls()
  const title = board.title || t('untitled')
  return (
    <div className={rowClasses} style={{ paddingLeft: INDENT }} onDragEnd={stopDragging}>
      <BoardIcon className="text-fg-subtle group-has-[a[aria-current=page]]/row:text-fg" />
      {renaming ? (
        <BoardRenameField board={board} onDone={() => setRenaming(false)} />
      ) : (
        <Link
          to={whiteboardPaths.board(workspace.slug, project.slug, board.id)}
          aria-current={active ? 'page' : undefined}
          draggable={canEdit}
          // Dropped on a page of the tree, it goes under that page.
          onDragStart={(event) =>
            startDragging(
              {
                id: board.id,
                projectId: project.id,
                parentId: null,
                ancestorIds: [],
                nextSiblingId: null,
                kind: 'whiteboard',
                title: board.title,
              },
              event,
            )
          }
          className={cn(
            'min-w-0 flex-1 self-stretch truncate leading-(--row-height) outline-offset-[-2px]',
            !board.title && 'text-fg-subtle',
          )}
        >
          {title}
        </Link>
      )}
      {(canEdit || favourites) && !renaming ? (
        <span className={hoverActions}>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <IconButton
                size="xs"
                label={t('tree.actions', { title })}
                icon={<Ellipsis aria-hidden className={iconSm} />}
                className={ghostOnCanvas}
              />
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start">
              <FavouriteMenuItem
                target={{ kind: 'whiteboard', target_id: board.id }}
                name={title}
              />
              {canEdit ? (
                <>
                  {favourites ? <DropdownMenuSeparator /> : null}
                  <DropdownMenuItem
                    icon={<PencilLine aria-hidden />}
                    onSelect={() => setRenaming(true)}
                  >
                    {t('tree.rename')}
                  </DropdownMenuItem>
                  <DropdownMenuItem icon={<FolderInput aria-hidden />} onSelect={onMove}>
                    {t('tree.moveTo')}
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem icon={<Trash2 aria-hidden />} onSelect={onTrash}>
                    {t('tree.trash')}
                  </DropdownMenuItem>
                </>
              ) : null}
            </DropdownMenuContent>
          </DropdownMenu>
        </span>
      ) : null}
    </div>
  )
}
