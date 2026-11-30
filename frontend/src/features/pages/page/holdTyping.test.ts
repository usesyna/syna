import { cleanup, fireEvent, renderHook } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useTitleFocus } from './holdTyping'

function setup() {
  const hook = renderHook(useTitleFocus)
  const title = document.createElement('textarea')
  document.body.append(title)
  title.focus()
  return { ...hook, title, user: userEvent.setup() }
}

/** The field that takes the keys while the body loads. */
function holder() {
  const element = document.activeElement
  expect(element).toBeInstanceOf(HTMLInputElement)
  return element as HTMLInputElement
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
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('', true)
    expect(document.querySelector('input')).toBeNull()
  })

  it('holds typing until the editor is ready', async () => {
    const { result, title, user } = setup()
    result.current.requestFocus(title)
    holder()
    await user.keyboard('# Ox{Backspace}k')
    expect(title).toHaveValue('')
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('# Ok', true)
    expect(document.querySelector('input')).toBeNull()
  })

  it('keeps AltGr characters and pasted text typed during a delayed sync', async () => {
    const { result, title, user } = setup()
    result.current.requestFocus(title)
    const input = holder()
    await user.keyboard('a')
    await user.paste(' pasted')
    // AltGr reaches the page as Control and Alt, and the browser writes the character itself.
    expect(fireEvent.keyDown(input, { key: '@', ctrlKey: true, altKey: true })).toBe(true)
    input.setRangeText('@', input.value.length, input.value.length, 'end')
    fireEvent.input(input)
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('a pasted@', true)
  })

  it('waits for a composition to be committed before handing it over', () => {
    const { result, title } = setup()
    result.current.requestFocus(title)
    const input = holder()
    fireEvent.compositionStart(input)
    fireEvent.input(input, { target: { value: 'ka' } })
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).not.toHaveBeenCalled()
    fireEvent.input(input, { target: { value: 'か' } })
    fireEvent.compositionEnd(input)
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('か', true)
  })

  it('leaves focus in a search input opened while waiting', async () => {
    const { result, title, user } = setup()
    const search = document.createElement('input')
    document.body.append(search)
    result.current.requestFocus(title)
    search.focus()
    await user.keyboard('x')
    expect(search).toHaveValue('x')
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(search)
  })

  it('gives text typed before focus moved to the body without taking focus back', async () => {
    const { result, title, user } = setup()
    const search = document.createElement('input')
    document.body.append(search)
    result.current.requestFocus(title)
    await user.keyboard('a')
    search.focus()
    expect(document.querySelectorAll('input')).toHaveLength(1)
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('a', false)
    expect(document.activeElement).toBe(search)
  })

  it('keeps the text for the body when the page is clicked', async () => {
    const { result, title, user } = setup()
    result.current.requestFocus(title)
    await user.keyboard('a')
    window.dispatchEvent(new Event('pointerdown'))
    expect(document.querySelector('input')).toBeNull()
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('a', false)
  })

  it('returns focus to the title when the body turns out to be read-only', async () => {
    const { result, title, user } = setup()
    result.current.requestFocus(title)
    await user.keyboard('x')
    result.current.onEditorReady(null)
    expect(document.activeElement).toBe(title)
    expect(title).toHaveValue('')
    expect(document.querySelector('input')).toBeNull()
  })

  it('drops held keys when the title is removed', async () => {
    const { result, title, user } = setup()
    result.current.requestFocus(title)
    await user.keyboard('x')
    title.remove()
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).not.toHaveBeenCalled()
    expect(document.querySelector('input')).toBeNull()
  })

  it('releases the keys on unmount', () => {
    const { result, title, unmount } = setup()
    result.current.requestFocus(title)
    unmount()
    expect(document.querySelector('input')).toBeNull()
  })

  it('keeps holding the keys through a slow sync', () => {
    vi.useFakeTimers()
    const { result, title } = setup()
    result.current.requestFocus(title)
    const input = holder()
    fireEvent.input(input, { target: { value: 'a' } })
    vi.advanceTimersByTime(60_000)
    expect(document.activeElement).toBe(input)
    fireEvent.input(input, { target: { value: 'ab' } })
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('ab', true)
  })

  it('gives the keys back to the title on Escape', async () => {
    const { result, title, user } = setup()
    result.current.requestFocus(title)
    await user.keyboard('a')
    const outer = vi.fn()
    window.addEventListener('keydown', outer)
    const escape = fireEvent.keyDown(holder(), { key: 'Escape' })
    window.removeEventListener('keydown', outer)
    expect(escape).toBe(false)
    expect(outer).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(title)
    expect(document.querySelector('input')).toBeNull()
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).not.toHaveBeenCalled()
  })
})
