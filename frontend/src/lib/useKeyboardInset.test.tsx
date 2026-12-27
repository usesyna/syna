import { act, renderHook } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { useKeyboardInset } from './useKeyboardInset'

const covered = () => document.documentElement.style.getPropertyValue('--keyboard')

afterEach(() => {
  vi.unstubAllGlobals()
  document.body.replaceChildren()
})

test('leaves room for a keyboard over the page, and none when nothing is being written', () => {
  const viewport = Object.assign(new EventTarget(), { height: 800, scale: 1, offsetTop: 0 })
  vi.stubGlobal('innerHeight', 800)
  vi.stubGlobal('visualViewport', viewport)
  vi.stubGlobal('matchMedia', () => ({
    matches: true,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
  const { unmount } = renderHook(() => useKeyboardInset())
  const resize = (height: number) =>
    act(() => {
      viewport.height = height
      viewport.dispatchEvent(new Event('resize'))
    })

  resize(760)
  expect(covered()).toBe('')

  const field = document.body.appendChild(document.createElement('textarea'))
  field.focus()
  resize(480)
  expect(covered()).toBe('320px')

  // Pinched in, the visible part is smaller but no keyboard is there.
  viewport.scale = 2
  resize(240)
  expect(covered()).toBe('320px')

  viewport.scale = 1
  resize(800)
  expect(covered()).toBe('0px')

  unmount()
  expect(covered()).toBe('')
})
