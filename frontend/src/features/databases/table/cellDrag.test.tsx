import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { useCellDrag } from './cellDrag'
import { GridStore } from './gridStore'

function setup() {
  const store = new GridStore()
  store.set({ cursor: { row: 0, col: 0 } })
  const hook = renderHook(() => useCellDrag(store))
  return { store, drag: hook.result.current }
}

afterEach(() => {
  Reflect.deleteProperty(document, 'visibilityState')
})

describe('cell drag selection', () => {
  it('does not extend when no drag was started', () => {
    const { store, drag } = setup()
    drag.enter({ buttons: 1 }, 3, 0)
    expect(store.get().cursor).toEqual({ row: 0, col: 0 })
    expect(store.range()).toBeNull()
  })

  it('extends while the primary button is held', () => {
    const { store, drag } = setup()
    drag.start()
    drag.enter({ buttons: 1 }, 2, 0)
    expect(store.range()).not.toBeNull()
    expect(store.get().cursor).toEqual({ row: 2, col: 0 })
  })

  it('stops for good when a cell is entered without the button pressed', () => {
    const { store, drag } = setup()
    drag.start()
    drag.enter({ buttons: 0 }, 2, 0)
    expect(drag.active()).toBe(false)
    drag.enter({ buttons: 1 }, 3, 0)
    expect(store.get().cursor).toEqual({ row: 0, col: 0 })
  })

  it.each(['mouseup', 'pointerup', 'pointercancel', 'blur'])('ends the drag on %s', (type) => {
    const { store, drag } = setup()
    drag.start()
    act(() => {
      window.dispatchEvent(new Event(type))
    })
    drag.enter({ buttons: 1 }, 2, 0)
    expect(store.get().cursor).toEqual({ row: 0, col: 0 })
  })

  it('ends the drag when the page becomes hidden', () => {
    const { store, drag } = setup()
    drag.start()
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' })
    act(() => {
      document.dispatchEvent(new Event('visibilitychange'))
    })
    drag.enter({ buttons: 1 }, 2, 0)
    expect(store.get().cursor).toEqual({ row: 0, col: 0 })
  })
})
