import { useCallback, useEffect, useRef } from 'react'
import type { PointerEvent, RefObject } from 'react'
import { rangeOf } from '../model/grid'
import type { CellPos } from '../model/grid'
import { fillRange, planFill } from '../model/spreadsheet'
import type { Property, Row } from '../model/types'
import type { PasteContext } from '../model/values'
import { primaryDown } from './cellDrag'
import type { GridStore } from './gridStore'

export function useFillDrag(
  store: GridStore,
  grid: RefObject<HTMLDivElement | null>,
  scroller: HTMLElement | null,
  horizontalScroller: HTMLElement | null,
  apply: (plan: ReturnType<typeof planFill>) => void,
) {
  const stop = useRef<(() => void) | null>(null)
  useEffect(() => () => stop.current?.(), [])

  return useCallback(
    (
      event: PointerEvent,
      getGrid: () => { rows: Row[]; props: Property[] },
      cells: PasteContext,
    ) => {
      const source = store.selection()
      const element = grid.current
      if (!source || !element || event.button !== 0 || !event.isPrimary) return
      const initial = getGrid()
      const sourceRows = initial.rows.slice(source.top, source.bottom + 1)
      const sourceProps = initial.props.slice(source.left, source.right + 1)
      event.preventDefault()
      event.stopPropagation()
      stop.current?.()
      element.focus({ preventScroll: true })
      const id = event.pointerId
      element.setPointerCapture(id)
      let x = event.clientX
      let y = event.clientY
      let copy = event.altKey
      let target: CellPos | null = null
      let frame = 0

      const show = () => {
        const { rows, props } = getGrid()
        if (
          sourceRows.some((row, index) => row.id !== rows[source.top + index]?.id) ||
          sourceProps.some((prop, index) => prop.id !== props[source.left + index]?.id)
        ) {
          store.set({ fill: null })
          return null
        }
        const cell = document.elementFromPoint(x, y)?.closest<HTMLElement>('[data-cell]')
        if (cell && element.contains(cell)) {
          const row = Number(cell.dataset.row)
          const col = Number(cell.dataset.col)
          if (row < rows.length && col < props.length) target = { row, col }
        }
        const range =
          target && target.row < rows.length && target.col < props.length
            ? fillRange(source, target)
            : null
        store.set({ fill: { ...planFill(source, range, rows, props, copy, cells), x, y, copy } })
        return range
      }

      const trackScroll = () => {
        if (scroller && horizontalScroller) {
          const box = scroller.getBoundingClientRect()
          const horizontalBox =
            scroller === horizontalScroller ? box : horizontalScroller.getBoundingClientRect()
          const inset = 28
          const dx = x < horizontalBox.left + inset ? -14 : x > horizontalBox.right - inset ? 14 : 0
          const dy = y < box.top + inset ? -14 : y > box.bottom - inset ? 14 : 0
          const beforeX = horizontalScroller.scrollLeft
          const beforeY = scroller.scrollTop
          if (dx) horizontalScroller.scrollLeft += dx
          if (dy) scroller.scrollTop += dy
          if (horizontalScroller.scrollLeft !== beforeX || scroller.scrollTop !== beforeY) show()
        }
        frame = requestAnimationFrame(trackScroll)
      }
      const move = (pointer: globalThis.PointerEvent) => {
        if (pointer.pointerId !== id) return
        if (!primaryDown(pointer)) return cleanup()
        x = pointer.clientX
        y = pointer.clientY
        copy = pointer.altKey
        show()
      }
      const release = (pointer: globalThis.PointerEvent) => {
        if (pointer.pointerId !== id) return
        x = pointer.clientX
        y = pointer.clientY
        copy = pointer.altKey
        const range = show()
        const plan = store.get().fill
        cleanup()
        if (!plan || !range) return
        const selection = rangeOf(
          { row: source.top, col: source.left },
          { row: range.bottom, col: range.right },
        )
        store.set({
          anchor: { row: selection.top, col: selection.left },
          cursor: { row: selection.bottom, col: selection.right },
        })
        apply(plan)
      }
      const key = (keyboard: globalThis.KeyboardEvent) => {
        if (keyboard.key === 'Escape') {
          keyboard.preventDefault()
          keyboard.stopPropagation()
          cleanup()
        } else if (keyboard.key === 'Alt' && copy !== keyboard.altKey) {
          copy = keyboard.altKey
          show()
        }
      }
      const hidden = () => {
        if (document.hidden) cleanup()
      }
      const cleanup = () => {
        stop.current = null
        cancelAnimationFrame(frame)
        window.removeEventListener('pointermove', move)
        window.removeEventListener('pointerup', release)
        window.removeEventListener('pointercancel', cleanup)
        window.removeEventListener('blur', cleanup)
        window.removeEventListener('keydown', key, true)
        window.removeEventListener('keyup', key, true)
        document.removeEventListener('visibilitychange', hidden)
        element.removeEventListener('lostpointercapture', cleanup)
        if (element.hasPointerCapture(id)) element.releasePointerCapture(id)
        store.set({ fill: null })
      }
      stop.current = cleanup
      window.addEventListener('pointermove', move)
      window.addEventListener('pointerup', release)
      window.addEventListener('pointercancel', cleanup)
      window.addEventListener('blur', cleanup)
      window.addEventListener('keydown', key, true)
      window.addEventListener('keyup', key, true)
      document.addEventListener('visibilitychange', hidden)
      element.addEventListener('lostpointercapture', cleanup)
      show()
      frame = requestAnimationFrame(trackScroll)
    },
    [store, grid, scroller, horizontalScroller, apply],
  )
}
