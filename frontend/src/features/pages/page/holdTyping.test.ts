import { cleanup, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useTitleFocus } from './holdTyping'

function setup() {
  const hook = renderHook(useTitleFocus)
  const title = document.createElement('textarea')
  document.body.append(title)
  title.focus()
  return { ...hook, title }
}

function press(key: string, target: EventTarget = window, options: KeyboardEventInit = {}) {
  const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...options })
  target.dispatchEvent(event)
  return event
}

describe('useTitleFocus', () => {
  afterEach(() => {
    cleanup()
    document.body.replaceChildren()
    vi.useRealTimers()
  })

  it('focuses a ready editor immediately', () => {
    const { result, title } = setup()
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    result.current.requestFocus(title)
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('')
  })

  it('holds typing until the editor is ready', () => {
    const { result, title } = setup()
    result.current.requestFocus(title)
    expect(document.activeElement).toBe(document.body)
    for (const key of ['#', ' ', 'O', 'x', 'Backspace', 'k']) {
      expect(press(key).defaultPrevented).toBe(true)
    }
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('# Ok')
    expect(press('z').defaultPrevented).toBe(false)
  })

  it('leaves focus and typing in a search input opened while waiting', () => {
    const { result, title } = setup()
    const search = document.createElement('input')
    document.body.append(search)
    result.current.requestFocus(title)
    expect(press('k', window, { metaKey: true }).defaultPrevented).toBe(false)
    search.focus()
    expect(press('x', search).defaultPrevented).toBe(false)
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(search)
  })

  it('returns focus to the title when the body turns out to be read-only', () => {
    const { result, title } = setup()
    result.current.requestFocus(title)
    press('x')
    result.current.onEditorReady(null)
    expect(document.activeElement).toBe(title)
    expect(title.value).toBe('')
    expect(press('x').defaultPrevented).toBe(false)
  })

  it('drops held keys when the title is removed', () => {
    const { result, title } = setup()
    result.current.requestFocus(title)
    title.remove()
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).not.toHaveBeenCalled()
    expect(press('x').defaultPrevented).toBe(false)
  })

  it('releases keys on unmount', () => {
    const { result, title, unmount } = setup()
    result.current.requestFocus(title)
    unmount()
    expect(press('x').defaultPrevented).toBe(false)
  })

  it('keeps holding the keys through a slow sync', () => {
    vi.useFakeTimers()
    const { result, title } = setup()
    result.current.requestFocus(title)
    press('a')
    vi.advanceTimersByTime(60_000)
    expect(press('b').defaultPrevented).toBe(true)
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('ab')
  })

  it('gives the keys back to the title on Escape', () => {
    const { result, title } = setup()
    result.current.requestFocus(title)
    press('a')
    const outer = vi.fn()
    window.addEventListener('keydown', outer)
    const escape = press('Escape', document.body)
    window.removeEventListener('keydown', outer)
    expect(escape.defaultPrevented).toBe(true)
    expect(outer).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(title)
    expect(press('b').defaultPrevented).toBe(false)
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).not.toHaveBeenCalled()
  })

  it.each(['pointerdown', 'blur'])('cancels on %s', (reason) => {
    const { result, title } = setup()
    result.current.requestFocus(title)
    window.dispatchEvent(new Event(reason))
    expect(press('x').defaultPrevented).toBe(false)
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).not.toHaveBeenCalled()
  })
})
