import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import type { PageOut } from '../api'
import { dropEarlyTyping, holdEarlyTyping, takeEarlyTyping } from './earlyTyping'
import { TitleField } from './TitleField'

vi.mock('@/lib/toast', () => ({ useToast: () => vi.fn() }))

afterEach(() => {
  cleanup()
  takeEarlyTyping()
  document.body.replaceChildren()
  vi.unstubAllGlobals()
})

function newTitle(onEnter = vi.fn()) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => Response.json({ id: 'new', ...(await request.json()) })),
  )
  const page = { id: 'new', title: '' } as PageOut
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TitleField page={page} editable autoFocus onEnter={onEnter} onPendingChange={vi.fn()} />
    </QueryClientProvider>,
  )
  return screen.getByRole('textbox', { name: 'Title' })
}

it('gives the keys typed while a page is created to its title, and what follows Enter to the body', async () => {
  const user = userEvent.setup()
  const shortcut = vi.fn((event: KeyboardEvent) => event.target)
  window.addEventListener('keydown', shortcut)
  holdEarlyTyping()
  await user.keyboard('Fast title check{Enter}first line')
  window.removeEventListener('keydown', shortcut)
  // A single-key shortcut sees a text field, so "c" does not open anything.
  expect(shortcut.mock.results.every(({ value }) => value instanceof HTMLTextAreaElement)).toBe(
    true,
  )

  const onEnter = vi.fn()
  const title = newTitle(onEnter)
  expect(title).toHaveValue('Fast title check')
  expect(onEnter).toHaveBeenCalledExactlyOnceWith(title, 'first line')
  expect([...document.querySelectorAll('textarea')]).toEqual([title])
})

it('focuses the new title with what was typed and no Enter', async () => {
  const user = userEvent.setup()
  holdEarlyTyping()
  await user.keyboard('Quick')
  const onEnter = vi.fn()
  const title = newTitle(onEnter)
  expect(title).toHaveValue('Quick')
  expect(title).toHaveFocus()
  expect(onEnter).not.toHaveBeenCalled()
})

it('drops what was typed when focus moves elsewhere, and gives focus back when creation fails', async () => {
  const user = userEvent.setup()
  const button = document.createElement('button')
  const other = document.createElement('input')
  document.body.append(button, other)

  holdEarlyTyping()
  await user.keyboard('lost')
  other.focus()
  expect(takeEarlyTyping()).toEqual({ title: '', body: null })

  button.focus()
  holdEarlyTyping()
  await user.keyboard('typed')
  dropEarlyTyping()
  expect(button).toHaveFocus()
  expect(document.querySelectorAll('textarea')).toHaveLength(0)
})
