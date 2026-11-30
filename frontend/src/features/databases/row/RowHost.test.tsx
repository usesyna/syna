import { render, renderHook, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { useTitleFocus } from '@/features/pages/page/holdTyping'
import { RowHost } from './RowHost'

it('returns focus to the centered row title and discards held text on Escape', async () => {
  const user = userEvent.setup()
  const { result } = renderHook(() => useTitleFocus())
  const onClose = vi.fn()
  render(
    <RowHost mode="center" userId="u1" onClose={onClose}>
      <div data-row-peek="" tabIndex={-1}>
        <textarea
          aria-label="Title"
          onKeyDown={(event) => {
            if (event.key !== 'Enter') return
            event.preventDefault()
            result.current.requestFocus(event.currentTarget)
          }}
        />
      </div>
    </RowHost>,
  )

  const title = screen.getByRole('textbox', { name: 'Title' })
  await user.click(title)
  await user.keyboard('{Enter}draft')
  const input = screen.getByRole('textbox', { name: '' })
  expect(input).toHaveValue('draft')
  await user.keyboard('{Escape}')

  expect(onClose).not.toHaveBeenCalled()
  expect(screen.getByRole('dialog')).toBeVisible()
  expect(title).toHaveFocus()
  expect(input).not.toBeInTheDocument()
  const focusStart = vi.fn()
  result.current.onEditorReady(focusStart)
  expect(focusStart).not.toHaveBeenCalled()
})
