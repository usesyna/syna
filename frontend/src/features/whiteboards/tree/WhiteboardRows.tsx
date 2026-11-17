import { Ellipsis, FolderInput, PencilLine, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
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
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { useRenameWhiteboard, useWhiteboards } from '../api'
import type { Whiteboard } from '../api'
import { BoardIcon } from '../BoardIcon'
import { MoveWhiteboardDialog } from '../MoveWhiteboardDialog'
import { whiteboardIdIn, whiteboardPaths } from '../paths'
import { useWhiteboardActions } from '../useWhiteboardActions'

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
  const title = board.title || t('untitled')
  return (
    <div className={rowClasses} style={{ paddingLeft: INDENT }}>
      <BoardIcon className="text-fg-subtle group-has-[a[aria-current=page]]/row:text-fg" />
      {renaming ? (
        <RenameField board={board} onDone={() => setRenaming(false)} />
      ) : (
        <Link
          to={whiteboardPaths.board(workspace.slug, project.slug, board.id)}
          aria-current={active ? 'page' : undefined}
          className={cn(
            'min-w-0 flex-1 self-stretch truncate leading-(--row-height) outline-offset-[-2px]',
            !board.title && 'text-fg-subtle',
          )}
        >
          {title}
        </Link>
      )}
      {canEdit && !renaming ? (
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
            </DropdownMenuContent>
          </DropdownMenu>
        </span>
      ) : null}
    </div>
  )
}

function RenameField({ board, onDone }: { board: Whiteboard; onDone: () => void }) {
  const { t } = useTranslation('whiteboards')
  const notify = useToast()
  const rename = useRenameWhiteboard()
  const [value, setValue] = useState(board.title)

  function save() {
    onDone()
    const title = value.trim()
    if (title === board.title) return
    rename.mutate(
      { whiteboardId: board.id, title },
      {
        onError: (error) =>
          notify({ tone: 'error', title: t('rename.failed'), description: errorMessage(error) }),
      },
    )
  }

  return (
    <input
      autoFocus
      aria-label={t('rename.label')}
      value={value}
      maxLength={255}
      placeholder={t('untitled')}
      onChange={(event) => setValue(event.target.value)}
      onFocus={(event) => event.target.select()}
      onBlur={save}
      onKeyDown={(event) => {
        if (event.key === 'Enter') {
          event.preventDefault()
          save()
        } else if (event.key === 'Escape') {
          event.preventDefault()
          onDone()
        }
      }}
      className="h-6 min-w-0 flex-1 rounded-xs border border-border-control bg-surface px-1.5 text-sm font-medium text-fg outline-none focus-visible:border-focus"
    />
  )
}
