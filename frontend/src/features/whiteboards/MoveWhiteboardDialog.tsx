import type { Project, Workspace } from '@/api/hooks'
import { MoveDialog } from '@/features/pages/tree/MoveDialog'
import type { Whiteboard } from './api'

/** Choose where a whiteboard goes: a page of any project, or the top level of one. */
export function MoveWhiteboardDialog({
  workspace,
  project,
  board,
  onClose,
}: {
  workspace: Workspace
  /** The project the whiteboard is in now. */
  project: Project
  board: Pick<Whiteboard, 'id' | 'title' | 'parent_page_id' | 'level_rank'>
  onClose: () => void
}) {
  return (
    <MoveDialog
      workspace={workspace}
      project={project}
      kind="whiteboard"
      page={{
        id: board.id,
        title: board.title,
        parent_id: board.parent_page_id,
        level_rank: board.level_rank,
        has_children: false,
      }}
      onClose={onClose}
    />
  )
}
