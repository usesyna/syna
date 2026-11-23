import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { useHistoryShortcut } from './historyShortcut'

it('uses the active history and gives text fields and document editors their own undo', () => {
  const database = vi.fn()
  const sidebar = vi.fn()

  function Fixture() {
    useHistoryShortcut('database', (direction) => ({ at: 1, run: () => database(direction) }))
    useHistoryShortcut('sidebar', (direction) => ({ at: 2, run: () => sidebar(direction) }), {
      fallback: true,
    })
    return (
      <>
        <div contentEditable suppressContentEditableWarning>
          <span data-testid="editor">Page content</span>
          <section contentEditable={false} data-undo-scope="database">
            <button>Card</button>
            <textarea aria-label="Notes" />
          </section>
        </div>
        <button data-undo-scope="sidebar">Navigation</button>
      </>
    )
  }

  render(<Fixture />)
  fireEvent.keyDown(screen.getByRole('button', { name: 'Card' }), { key: 'z', metaKey: true })
  fireEvent.keyDown(screen.getByRole('button', { name: 'Card' }), { key: 'y', ctrlKey: true })
  fireEvent.keyDown(screen.getByRole('textbox', { name: 'Notes' }), { key: 'z', ctrlKey: true })
  fireEvent.keyDown(screen.getByTestId('editor'), { key: 'z', ctrlKey: true })
  fireEvent.keyDown(screen.getByRole('button', { name: 'Navigation' }), { key: 'z', ctrlKey: true })
  expect(database.mock.calls).toEqual([['undo'], ['redo']])
  expect(sidebar.mock.calls).toEqual([['undo']])
})

it('ignores every form control and open dialogs even when history is available behind them', () => {
  const undo = vi.fn()
  function Fixture({ open }: { open: boolean }) {
    useHistoryShortcut('sidebar', () => ({ at: 1, run: undo }), { fallback: true })
    return (
      <>
        <button>Sidebar</button>
        <select aria-label="Visibility">
          <option>Private</option>
        </select>
        <input type="checkbox" aria-label="Toggle" />
        <dialog open={open}>
          <button>Cancel</button>
        </dialog>
      </>
    )
  }

  const { rerender } = render(<Fixture open />)
  const press = (target: Element) => fireEvent.keyDown(target, { key: 'z', ctrlKey: true })
  press(screen.getByRole('combobox'))
  press(screen.getByRole('checkbox'))
  press(screen.getByRole('button', { name: 'Cancel' }))
  press(screen.getByRole('button', { name: 'Sidebar' }))
  expect(undo).not.toHaveBeenCalled()
  rerender(<Fixture open={false} />)
  press(screen.getByRole('combobox'))
  press(screen.getByRole('checkbox'))
  expect(undo).not.toHaveBeenCalled()
  press(screen.getByRole('button', { name: 'Sidebar' }))
  expect(undo).toHaveBeenCalledOnce()
})
