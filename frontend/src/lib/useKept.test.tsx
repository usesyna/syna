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

function Drawer({ open, stays, onMount }: { open: boolean; stays: boolean; onMount: () => void }) {
  const { kept, place } = useKept(<Note onMount={onMount} />, stays)
  return (
    <>
      <input aria-label="Search" />
      {kept}
      {open ? <div ref={place} /> : null}
    </>
  )
}

test('waits out of the page when asked, and does not take the focus coming back', async () => {
  const onMount = vi.fn()
  const { rerender } = render(<Drawer open={false} stays onMount={onMount} />)
  expect(onMount).not.toHaveBeenCalled()
  rerender(<Drawer open stays onMount={onMount} />)
  await userEvent.type(screen.getByRole('textbox', { name: 'Note' }), 'half a line')

  rerender(<Drawer open={false} stays onMount={onMount} />)
  expect(screen.queryByRole('textbox', { name: 'Note' })).toBeNull()
  const search = screen.getByRole('textbox', { name: 'Search' })
  await userEvent.click(search)
  rerender(<Drawer open stays onMount={onMount} />)
  expect(screen.getByRole('textbox', { name: 'Note' })).toHaveValue('half a line')
  expect(search).toHaveFocus()
  expect(onMount).toHaveBeenCalledTimes(1)

  rerender(<Drawer open={false} stays={false} onMount={onMount} />)
  rerender(<Drawer open stays={false} onMount={onMount} />)
  expect(screen.getByRole('textbox', { name: 'Note' })).toHaveValue('')
})

function Clock({ onTick }: { onTick: () => void }) {
  useEffect(() => {
    window.addEventListener('keydown', onTick)
    return () => window.removeEventListener('keydown', onTick)
  }, [onTick])
  return <textarea aria-label="Note" />
}

function Column({ open, onTick }: { open: boolean; onTick: () => void }) {
  const { kept, place } = useKept(<Clock onTick={onTick} />, true, !open)
  return (
    <>
      {kept}
      {open ? <div ref={place} /> : null}
    </>
  )
}

test('runs nothing while it rests, and goes on from there', async () => {
  const onTick = vi.fn()
  const { rerender } = render(<Column open onTick={onTick} />)
  await userEvent.type(screen.getByRole('textbox'), 'ab')
  expect(onTick).toHaveBeenCalledTimes(2)
  rerender(<Column open={false} onTick={onTick} />)
  await userEvent.keyboard('cd')
  expect(onTick).toHaveBeenCalledTimes(2)
  rerender(<Column open onTick={onTick} />)
  expect(screen.getByRole('textbox')).toHaveValue('ab')
  await userEvent.keyboard('e')
  expect(onTick).toHaveBeenCalledTimes(3)
})
