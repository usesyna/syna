import type { MoveTarget } from '../api'

export type DropPosition = 'before' | 'inside' | 'after'

/** A row of the tree, where it sits: the page dragged, or the one it is over. */
export interface DropRow {
  id: string
  projectId: string
  parentId: string | null
  /** From the top level down to the parent. */
  ancestorIds: string[]
  /** The sibling right after this row; null for the last one. */
  nextSiblingId: string | null
}

/** Where a pointer over a row drops: the top and bottom quarters go between rows. */
export function dropPosition(offsetY: number, height: number): DropPosition {
  if (offsetY < height / 4) return 'before'
  if (offsetY > (height * 3) / 4) return 'after'
  return 'inside'
}

/** The move a drop asks for, or null when it is not allowed or changes nothing. */
export function dropTarget(
  source: DropRow,
  row: DropRow,
  position: DropPosition,
): MoveTarget | null {
  // A page never goes inside itself or one of its own children.
  if (row.id === source.id || row.ancestorIds.includes(source.id)) return null
  const projectId = row.projectId !== source.projectId ? row.projectId : undefined
  const sameParent = !projectId && row.parentId === source.parentId
  switch (position) {
    case 'inside':
      if (!projectId && source.parentId === row.id) return null
      return { projectId, parentId: row.id, beforeId: null }
    case 'before':
      if (sameParent && source.nextSiblingId === row.id) return null
      return { projectId, parentId: row.parentId, beforeId: row.id }
    case 'after':
      if (sameParent && row.nextSiblingId === source.id) return null
      return { projectId, parentId: row.parentId, beforeId: row.nextSiblingId }
  }
}

/** One step up or down among the siblings, or null at the end of the list. */
export function stepTarget(
  siblingIds: string[],
  pageId: string,
  parentId: string | null,
  direction: 'up' | 'down',
): MoveTarget | null {
  const index = siblingIds.indexOf(pageId)
  if (index === -1) return null
  if (direction === 'up') {
    const previous = siblingIds[index - 1]
    return previous ? { parentId, beforeId: previous } : null
  }
  if (index === siblingIds.length - 1) return null
  return { parentId, beforeId: siblingIds[index + 2] ?? null }
}
