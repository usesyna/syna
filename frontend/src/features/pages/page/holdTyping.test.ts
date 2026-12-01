import { cleanup, fireEvent, renderHook } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode, useLayoutEffect, useRef } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useTitleFocus } from './holdTyping'

function setup() {
  const hook = renderHook(({ active }) => useTitleFocus(active), {
    initialProps: { active: true },
  })
  const title = document.createElement('textarea')
  document.body.append(title)
  title.focus()
  return { ...hook, title, user: userEvent.setup() }
}

/** The field that takes the keys while the body loads. */
function holder() {
  const element = document.activeElement
  expect(element).toBeInstanceOf(HTMLTextAreaElement)
  expect(element?.previousElementSibling).toBeInstanceOf(HTMLTextAreaElement)
  return element as HTMLTextAreaElement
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
    expect([...document.querySelectorAll('textarea')]).toEqual([title])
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
    expect([...document.querySelectorAll('textarea')]).toEqual([title])
  })

  it('keeps paragraph breaks typed or pasted before the editor is ready', async () => {
    const { result, title, user } = setup()
    result.current.requestFocus(title)
    await user.keyboard('first{Enter}second')
    await user.paste('one\ntwo')
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('first\nsecondone\ntwo', true)
  })

  it('keeps typing in order when Enter is pressed in the same title again', async () => {
    const { result, title, user } = setup()
    result.current.requestFocus(title)
    await user.keyboard('abc')
    title.focus()
    result.current.requestFocus(title)
    await user.keyboard('def')
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('abcdef', true)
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

  it('gives the title its keys back during a composition when there is no editor', () => {
    const { result, title } = setup()
    result.current.requestFocus(title)
    const input = holder()
    fireEvent.compositionStart(input)
    fireEvent.input(input, { target: { value: 'ka' } })
    result.current.onEditorReady(null)
    expect(title).toHaveFocus()
    expect([...document.querySelectorAll('textarea')]).toEqual([title])
  })

  it('keeps a composition for the body when the window loses focus before it is ready', () => {
    const { result, title } = setup()
    result.current.requestFocus(title)
    const input = holder()
    fireEvent.input(input, { target: { value: 'a' } })
    fireEvent.compositionStart(input)
    fireEvent.input(input, { target: { value: 'aか' } })
    window.dispatchEvent(new Event('blur'))
    expect([...document.querySelectorAll('textarea')]).toEqual([title])
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('aか', false)
  })

  it('gives a composition to a ready body when the window loses focus', () => {
    const { result, title } = setup()
    result.current.requestFocus(title)
    const input = holder()
    fireEvent.input(input, { target: { value: 'a' } })
    fireEvent.compositionStart(input)
    fireEvent.input(input, { target: { value: 'aか' } })
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).not.toHaveBeenCalled()
    window.dispatchEvent(new Event('blur'))
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('aか', false)
    expect([...document.querySelectorAll('textarea')]).toEqual([title])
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
    expect([...document.querySelectorAll('textarea')]).toEqual([title])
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
    expect([...document.querySelectorAll('textarea')]).toEqual([title])
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('a', false)
  })

  it('keeps typed text without taking focus back when the window loses focus', async () => {
    const { result, title, user } = setup()
    result.current.requestFocus(title)
    title.dispatchEvent(new Event('blur', { bubbles: true }))
    await user.keyboard('a')
    window.dispatchEvent(new Event('blur'))
    expect([...document.querySelectorAll('textarea')]).toEqual([title])
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('a', false)
  })

  it('ends an empty handoff when the window loses focus', () => {
    const { result, title } = setup()
    result.current.requestFocus(title)
    window.dispatchEvent(new Event('blur'))
    expect([...document.querySelectorAll('textarea')]).toEqual([title])
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).not.toHaveBeenCalled()
  })

  it('returns focus to the title when the body turns out to be read-only', async () => {
    const { result, title, user } = setup()
    result.current.requestFocus(title)
    await user.keyboard('x')
    result.current.onEditorReady(null)
    expect(document.activeElement).toBe(title)
    expect(title).toHaveValue('')
    expect([...document.querySelectorAll('textarea')]).toEqual([title])
  })

  it('drops held keys when the title is removed', async () => {
    const { result, title, user } = setup()
    result.current.requestFocus(title)
    await user.keyboard('x')
    title.remove()
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).not.toHaveBeenCalled()
    expect(document.querySelector('textarea')).toBeNull()
  })

  it('ends the handoff when the body can no longer be edited', async () => {
    const { result, rerender, title, user } = setup()
    result.current.requestFocus(title)
    await user.keyboard('x')
    // The server refused the session before the body synced: the body never becomes ready.
    rerender({ active: false })
    expect([...document.querySelectorAll('textarea')]).toEqual([title])
    expect(document.activeElement).toBe(title)
    await user.keyboard('y')
    expect(title).toHaveValue('y')
    result.current.requestFocus(title)
    expect(document.activeElement).toBe(title)
  })

  it('ends the handoff when the title is replaced by a heading', async () => {
    const { result, rerender, title, user } = setup()
    result.current.requestFocus(title)
    await user.keyboard('x')
    title.remove()
    rerender({ active: false })
    expect(document.querySelector('textarea')).toBeNull()
    expect(document.activeElement).toBe(document.body)
  })

  it('keeps every key typed fast when the new title hands over while it mounts', async () => {
    const title = document.createElement('textarea')
    document.body.append(title)
    title.focus()
    const user = userEvent.setup()
    // A new title takes Enter and the text typed during creation in its first layout effect,
    // before the page's own effects; StrictMode then unmounts and mounts the page at once.
    const { result } = renderHook(
      () => {
        const focus = useTitleFocus()
        const once = useRef(false)
        useLayoutEffect(() => {
          if (once.current) return
          once.current = true
          focus.requestFocus(title, 'Written')
        })
        return focus
      },
      { wrapper: StrictMode },
    )
    await Promise.resolve()
    holder()
    await user.keyboard(' straight away')
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).toHaveBeenCalledExactlyOnceWith('Written straight away', true)
    expect([...document.querySelectorAll('textarea')]).toEqual([title])
  })

  it('releases the keys on unmount', async () => {
    const { result, title, unmount } = setup()
    result.current.requestFocus(title)
    unmount()
    await Promise.resolve()
    expect([...document.querySelectorAll('textarea')]).toEqual([title])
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
    expect([...document.querySelectorAll('textarea')]).toEqual([title])
    const focusStart = vi.fn()
    result.current.onEditorReady(focusStart)
    expect(focusStart).not.toHaveBeenCalled()
  })
})
