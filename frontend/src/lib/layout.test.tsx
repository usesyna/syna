import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

let room = { width: 1440, height: 900, touch: false }
const listeners = new Set<() => void>()

function matches(query: string) {
  if (query === '(hover: none)') return room.touch
  const [, side, limit] = /\((?:max)-(width|height): ([\d.]+)px\)/.exec(query)!
  return room[side as 'width' | 'height'] <= Number(limit)
}

function resize(width: number, height: number, touch = false) {
  act(() => {
    room = { width, height, touch }
    for (const listener of listeners) listener()
  })
}

beforeEach(() => {
  vi.resetModules()
  listeners.clear()
  room = { width: 1440, height: 900, touch: false }
  vi.stubGlobal('matchMedia', (query: string) => ({
    get matches() {
      return matches(query)
    },
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  }))
})

afterEach(() => {
  vi.unstubAllGlobals()
  document.body.replaceChildren()
  delete document.documentElement.dataset.layout
})

test.each([
  ['a phone', 390, 844, 'phone'],
  ['a folded phone', 466, 678, 'phone'],
  ['a phone on its side', 874, 402, 'phone'],
  ['just short of the strip', 639, 900, 'phone'],
  ['the strip begins', 640, 480, 'narrow'],
  ['an open phone', 669, 951, 'narrow'],
  ['an open phone on its side', 951, 669, 'narrow'],
  ['just short of the sidebar', 999, 900, 'narrow'],
  ['the sidebar begins', 1000, 700, 'full'],
])('%s: %i by %i is %s', async (_, width, height, expected) => {
  const { useLayout } = await import('./layout')
  const { result } = renderHook(() => useLayout())
  resize(width, height)
  expect(result.current).toBe(expected)
  expect(document.documentElement.dataset.layout).toBe(expected)
})

test('a keyboard that shortens the page does not change the layout', async () => {
  const { useLayout } = await import('./layout')
  const { result } = renderHook(() => useLayout())
  resize(951, 669, true)
  const field = document.body.appendChild(document.createElement('textarea'))
  field.focus()
  resize(951, 330, true)
  expect(result.current).toBe('narrow')
})

test('what is open keeps its form until it closes', async () => {
  const { useHeldPhone } = await import('./layout')
  const { result, rerender } = renderHook(({ open }) => useHeldPhone(open), {
    initialProps: { open: true },
  })
  resize(466, 678)
  expect(result.current).toBe(false)
  rerender({ open: false })
  expect(result.current).toBe(true)
})
