import { pagePaths } from '@/features/pages/paths'
import { whiteboardPaths } from '@/features/whiteboards/paths'

/** What a memory item may mirror: a page, a whiteboard, or neither (a source or fact). */
export interface Mirror {
  page_id?: string | null
  whiteboard_id?: string | null
}

/**
 * The route of the page or whiteboard an item mirrors, or null when it mirrors neither.
 * Both routes follow the item to its project, so '-' stands in for a slug not known yet.
 */
export function mirrorPath(workspace: string, project: string, mirror: Mirror): string | null {
  if (mirror.page_id) return pagePaths.page(workspace, project, mirror.page_id)
  if (mirror.whiteboard_id) return whiteboardPaths.board(workspace, project, mirror.whiteboard_id)
  return null
}
