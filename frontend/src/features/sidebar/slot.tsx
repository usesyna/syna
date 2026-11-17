import { createContext, useContext } from 'react'
import type { DragEvent, KeyboardEvent, MouseEvent, ReactNode } from 'react'

/**
 * What the sidebar hands to a row another feature renders (a project's page
 * tree, the header of Conversations): the handle to drag it by, the "…" menu,
 * and the right click and keyboard ways to open that menu.
 */
export interface ArrangeSlotValue {
  handle: {
    draggable?: boolean
    onDragStart: (event: DragEvent) => void
    onDragEnd: () => void
  }
  rowProps: {
    onContextMenu: (event: MouseEvent) => void
    onKeyDown: (event: KeyboardEvent) => void
  }
  menu: ReactNode
  /** Everything inside is hidden: the row says so quietly. */
  allHidden?: boolean
}

const ArrangeSlotContext = createContext<ArrangeSlotValue | null>(null)

export const ArrangeSlot = ArrangeSlotContext.Provider

/** The arranging of the row being rendered; null outside an arranged sidebar. */
export function useArrangeSlot(): ArrangeSlotValue | null {
  return useContext(ArrangeSlotContext)
}
