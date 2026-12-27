import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useEffect } from 'react'
import { expect, test, vi } from 'vitest'
import { useKept } from './useKept'

function Note({ onMount }: { onMount: () => void }) {
  useEffect(onMount, [onMount])
  return <textarea aria-label="Note" />
}

function Page({ wide, onMount }: { wide: boolean; onMount: () => void }) {
  const { kept, place } = useKept(<Note onMount={onMount} />)
  return (
    <>
      {kept}
      {wide ? (
        <aside>
          <div ref={place} />
        </aside>
      ) : (
        <section>
          <div ref={place} />
        </section>
      )}
    </>
  )
}

test('keeps text, caret and focus while its place changes', async () => {
  const onMount = vi.fn()
  const { rerender } = render(<Page wide onMount={onMount} />)
  const note = screen.getByRole<HTMLTextAreaElement>('textbox')
  await userEvent.type(note, 'half a line')
  note.setSelectionRange(4, 4)

  rerender(<Page wide={false} onMount={onMount} />)

  expect(screen.getByRole('textbox')).toBe(note)
  expect(note.closest('section')).not.toBeNull()
  expect(note).toHaveValue('half a line')
  expect(note).toHaveFocus()
  expect(note.selectionStart).toBe(4)
  expect(onMount).toHaveBeenCalledTimes(1)
})
