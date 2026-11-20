import { useEffect, useMemo } from 'react'
import type { GridStore } from './gridStore'

/** Whether the primary button is still held: after a lost mouseup it is not. */
export const primaryDown = (event: { buttons: number }): boolean => (event.buttons & 1) === 1

export interface CellDrag {
  start: () => void
  end: () => void
  active: () => boolean
  /** Extends the range to the cell under the pointer, only while the button is held. */
  enter: (event: { buttons: number }, row: number, col: number) => void
}

export function createCellDrag(store: GridStore): CellDrag {
  let dragging = false
  return {
    start: () => {
      dragging = true
    },
    end: () => {
      dragging = false
    },
    active: () => dragging,
    enter: (event, row, col) => {
      if (!dragging) return
      if (!primaryDown(event)) {
        dragging = false
        return
      }
      const { cursor, anchor } = store.get()
      store.set({ anchor: anchor ?? cursor, cursor: { row, col } })
    },
  }
}

/** A drag selection that ends however the pointer stops: release, cancel, lost focus. */
export function useCellDrag(store: GridStore): CellDrag {
  const drag = useMemo(() => createCellDrag(store), [store])
  useEffect(() => {
    const end = () => drag.end()
    const hidden = () => {
      if (document.visibilityState === 'hidden') drag.end()
    }
    window.addEventListener('mouseup', end)
    window.addEventListener('pointerup', end)
    window.addEventListener('pointercancel', end)
    window.addEventListener('blur', end)
    document.addEventListener('visibilitychange', hidden)
    return () => {
      window.removeEventListener('mouseup', end)
      window.removeEventListener('pointerup', end)
      window.removeEventListener('pointercancel', end)
      window.removeEventListener('blur', end)
      document.removeEventListener('visibilitychange', hidden)
    }
  }, [drag])
  return drag
}
