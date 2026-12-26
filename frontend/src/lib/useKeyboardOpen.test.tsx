import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { useKeyboardOpen } from './useKeyboardOpen'

function Field() {
  return (
    <>
      <input />
      <output>{useKeyboardOpen() ? 'open' : 'closed'}</output>
    </>
  )
}

const viewport = Object.assign(new EventTarget(), { height: 740, scale: 1 })
let now = 0

/** `page` is the height of the page itself, which a keyboard laid over it does not change. */
function resize(width: number, height: number, page = height, later = 1000) {
  now += later
  act(() => {
    window.innerWidth = width
    window.innerHeight = page
    viewport.height = height
    viewport.dispatchEvent(new Event('resize'))
  })
}
const keyboard = () => screen.getByRole('status').textContent

beforeEach(() => {
  now = 0
  viewport.height = 740
  vi.spyOn(performance, 'now').mockImplementation(() => now)
  vi.stubGlobal('innerWidth', 360)
  vi.stubGlobal('innerHeight', 740)
  vi.stubGlobal('visualViewport', viewport)
  vi.stubGlobal('matchMedia', () => ({
    matches: true,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
  render(<Field />)
})
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

test('the keyboard is open while a field has the focus and the page is much shorter', () => {
  act(() => screen.getByRole('textbox').focus())
  expect(keyboard()).toBe('closed')
  resize(360, 440)
  expect(keyboard()).toBe('open')
  resize(360, 740)
  expect(keyboard()).toBe('closed')
})

test('it stays open when the phone turns, until it is put away', () => {
  act(() => screen.getByRole('textbox').focus())
  resize(360, 440)
  resize(740, 180)
  expect(keyboard()).toBe('open')
  resize(740, 360)
  expect(keyboard()).toBe('closed')
  resize(740, 180)
  expect(keyboard()).toBe('open')
})

test('a phone that turns without a keyboard has none', () => {
  act(() => screen.getByRole('textbox').focus())
  resize(740, 360)
  expect(keyboard()).toBe('closed')
})

test('a keyboard over the page is followed also while the phone turns', () => {
  act(() => screen.getByRole('textbox').focus())
  resize(360, 440, 740)
  expect(keyboard()).toBe('open')
  resize(740, 180, 360)
  expect(keyboard()).toBe('open')
  resize(740, 360, 360, 100)
  expect(keyboard()).toBe('closed')
  resize(360, 740, 740)
  resize(360, 440, 740, 100)
  expect(keyboard()).toBe('open')
})
