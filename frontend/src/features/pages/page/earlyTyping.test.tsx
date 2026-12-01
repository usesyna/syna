import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { act } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import type { PageOut } from '../api'
import {
  createdEarlyTyping,
  dropEarlyTyping,
  holdEarlyTyping,
  releaseEarlyTyping,
  takeEarlyTyping,
} from './earlyTyping'
import { TitleField } from './TitleField'

vi.mock('@/lib/toast', () => ({ useToast: () => vi.fn() }))

afterEach(() => {
  cleanup()
  releaseEarlyTyping()
  document.body.replaceChildren()
  vi.unstubAllGlobals()
})

function newTitle(typing: number | undefined, onEnter = vi.fn()) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => Response.json({ id: 'new', ...(await request.json()) })),
  )
  const page = { id: 'new', title: '' } as PageOut
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TitleField
        page={page}
        editable
        autoFocus
        typing={typing}
        onEnter={onEnter}
        onPendingChange={vi.fn()}
      />
    </QueryClientProvider>,
  )
  return screen.getByRole('textbox', { name: 'Title' })
}

it('gives the keys typed while a page is created to its title, and what follows Enter to the body', async () => {
  const user = userEvent.setup()
  const shortcut = vi.fn()
  window.addEventListener('keydown', shortcut)
  const typing = holdEarlyTyping()
  await user.keyboard('Fast title check{Enter}first line')
  window.removeEventListener('keydown', shortcut)
  // A single-key shortcut sees a text field, so "c" does not open anything.
  for (const [event] of shortcut.mock.calls as [KeyboardEvent][]) {
    expect(event.target).toBeInstanceOf(HTMLTextAreaElement)
  }

  const onEnter = vi.fn()
  const title = newTitle(typing, onEnter)
  expect(title).toHaveValue('Fast title check')
  expect(onEnter).toHaveBeenCalledExactlyOnceWith(title, 'first line')
  expect([...document.querySelectorAll('textarea')]).toEqual([title])
})

it('keeps the keys when a closing menu hands focus back to its button', async () => {
  const user = userEvent.setup()
  const trigger = document.createElement('button')
  document.body.append(trigger)
  const shortcut = vi.fn()
  window.addEventListener('keydown', shortcut)
  const typing = holdEarlyTyping()
  trigger.focus()
  await user.keyboard('cab{Backspace}')
  window.removeEventListener('keydown', shortcut)
  expect(shortcut).not.toHaveBeenCalled()
  expect(newTitle(typing)).toHaveValue('ca')
})

it('gives each new page only the keys typed for it', async () => {
  const user = userEvent.setup()
  const first = holdEarlyTyping()
  await user.keyboard('for the first')
  const second = holdEarlyTyping()
  await user.keyboard('for the second')
  // The first page arrives late: the second creation's text is not its own.
  expect(takeEarlyTyping(first)).toEqual({ title: '', body: null })
  expect(takeEarlyTyping(second)).toEqual({ title: 'for the second', body: null })
})

it('stops at the length a title may have', async () => {
  const user = userEvent.setup()
  const typing = holdEarlyTyping()
  await user.paste('x'.repeat(300))
  expect(newTitle(typing)).toHaveValue('x'.repeat(255))
})

it('focuses the new title with what was typed and no Enter', async () => {
  const user = userEvent.setup()
  const typing = holdEarlyTyping()
  await user.keyboard('Quick')
  const onEnter = vi.fn()
  const title = newTitle(typing, onEnter)
  expect(title).toHaveValue('Quick')
  expect(title).toHaveFocus()
  expect(onEnter).not.toHaveBeenCalled()
})

it('drops what was typed when another field takes focus, and gives focus back when creation fails', async () => {
  const user = userEvent.setup()
  const button = document.createElement('button')
  const other = document.createElement('input')
  document.body.append(button, other)

  const lost = holdEarlyTyping()
  await user.keyboard('lost')
  other.focus()
  expect(takeEarlyTyping(lost)).toEqual({ title: '', body: null })

  button.focus()
  const failed = holdEarlyTyping()
  await user.keyboard('typed')
  dropEarlyTyping(failed)
  expect(button).toHaveFocus()
  expect(document.querySelectorAll('textarea')).toHaveLength(0)
})

it('gives the keys back to the page when the new title never takes them', async () => {
  vi.useFakeTimers()
  try {
    const typing = holdEarlyTyping()
    createdEarlyTyping(typing)
    act(() => void vi.advanceTimersByTime(3_000))
    expect(document.querySelectorAll('textarea')).toHaveLength(0)
    const pressed = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })
    document.body.dispatchEvent(pressed)
    expect(pressed.defaultPrevented).toBe(false)
  } finally {
    vi.useRealTimers()
  }
})
