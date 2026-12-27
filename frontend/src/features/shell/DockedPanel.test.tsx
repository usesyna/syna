import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { Dialog, DialogContent, DialogHeader, DialogTrigger } from '@/components/ui/Dialog'
import { DockedPanel } from './DockedPanel'
import { ShellContext } from './ShellContext'
import type { PanelMode, ShellContextValue } from './ShellContext'

const dock = document.body.appendChild(document.createElement('div'))

function panel(panelMode: PanelMode, onOpenChange = vi.fn()) {
  return (
    <ShellContext.Provider
      value={
        { panelMode, dockTarget: dock, claimDock: () => () => {} } as unknown as ShellContextValue
      }
    >
      <DockedPanel label="Notes" open onOpenChange={onOpenChange}>
        <textarea aria-label="Note" />
        <Popover>
          <PopoverTrigger>Colours</PopoverTrigger>
          <PopoverContent>
            <button type="button">Green</button>
          </PopoverContent>
        </Popover>
        <Dialog>
          <DialogTrigger>Rename</DialogTrigger>
          <DialogContent aria-describedby={undefined}>
            <DialogHeader title="New name" />
            <input aria-label="Name" />
          </DialogContent>
        </Dialog>
      </DockedPanel>
    </ShellContext.Provider>
  )
}

test('keeps what is written in it from one form to another', async () => {
  const { rerender } = render(panel('docked'))
  const note = screen.getByRole<HTMLTextAreaElement>('textbox')
  await userEvent.type(note, 'half a line')
  note.setSelectionRange(4, 4)

  for (const [mode, role] of [
    ['overlay', 'dialog'],
    ['sheet', 'dialog'],
    ['docked', 'complementary'],
  ] as const) {
    rerender(panel(mode))
    expect(screen.getByRole(role, { name: 'Notes' })).toContainElement(note)
    expect(note).toHaveValue('half a line')
    expect(note).toHaveFocus()
    expect(note.selectionStart).toBe(4)
  }
})

test('stays open while a layer opened from it is used', async () => {
  const onOpenChange = vi.fn()
  render(panel('overlay', onOpenChange))
  await userEvent.click(screen.getByRole('button', { name: 'Colours' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Green' }))
  expect(onOpenChange).not.toHaveBeenCalled()
  expect(screen.getByRole('button', { name: 'Green' })).toBeVisible()
})

test('a dialog opened from it stays above it and in use', async () => {
  const { rerender } = render(panel('docked'))
  await userEvent.click(screen.getByRole('button', { name: 'Rename' }))
  await userEvent.type(screen.getByRole('textbox', { name: 'Name' }), 'Quay')
  rerender(panel('overlay'))
  const name = screen.getByRole('textbox', { name: 'Name' })
  expect(name).toHaveValue('Quay')
  expect(name).toHaveFocus()
  // What is behind the dialog is out of reach for a screen reader too.
  expect(document.querySelector('aside[aria-label="Notes"]')).toHaveAttribute('inert')

  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('textbox', { name: 'Name' })).toBeNull()
  expect(await screen.findByRole('dialog', { name: 'Notes' })).toBeVisible()
})
