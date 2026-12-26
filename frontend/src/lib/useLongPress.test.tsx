import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { createPortal } from 'react-dom'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { useLongPress } from './useLongPress'

const pressed = vi.fn()
const clicked = vi.fn()

function Row() {
  return (
    <div {...useLongPress(pressed)} onClick={clicked}>
      <p>Text</p>
      <button type="button">Reply</button>
      {createPortal(<p>Dialog</p>, document.body)}
    </div>
  )
}

const finger = { pointerType: 'touch', isPrimary: true, clientX: 10, clientY: 10 }

beforeEach(() => {
  vi.useFakeTimers()
  render(<Row />)
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.clearAllMocks()
})

test('a finger that rests opens the actions, and lifting it clicks nothing', () => {
  const text = screen.getByText('Text')
  fireEvent.pointerDown(text, finger)
  act(() => vi.advanceTimersByTime(500))
  expect(pressed).toHaveBeenCalledOnce()
  fireEvent.pointerUp(text, finger)
  fireEvent.click(text)
  expect(clicked).not.toHaveBeenCalled()
  // The next tap counts, however soon it comes.
  fireEvent.pointerDown(text, finger)
  fireEvent.pointerUp(text, finger)
  fireEvent.click(text)
  expect(clicked).toHaveBeenCalledOnce()
})

test('a scroll, a tap, a mouse and a button inside are not a long press', () => {
  const text = screen.getByText('Text')
  fireEvent.pointerDown(text, finger)
  fireEvent.pointerMove(text, { ...finger, clientY: 40 })
  act(() => vi.advanceTimersByTime(500))
  fireEvent.pointerDown(text, finger)
  fireEvent.pointerUp(text, finger)
  act(() => vi.advanceTimersByTime(500))
  fireEvent.pointerDown(text, { ...finger, pointerType: 'mouse' })
  act(() => vi.advanceTimersByTime(500))
  fireEvent.pointerDown(screen.getByRole('button'), finger)
  act(() => vi.advanceTimersByTime(500))
  expect(pressed).not.toHaveBeenCalled()
})

test('a finger on a dialog of the element is not on the element', () => {
  fireEvent.pointerDown(screen.getByText('Dialog'), finger)
  act(() => vi.advanceTimersByTime(500))
  expect(pressed).not.toHaveBeenCalled()
})
