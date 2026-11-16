import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { Button } from './Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTrigger,
} from './Dialog'

function Example() {
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button>Raise level</Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader title="Raise this page to Confidential?" />
        <DialogBody>
          <DialogDescription>Six members will lose access.</DialogDescription>
        </DialogBody>
        <DialogFooter>
          <Button>Cancel</Button>
          <Button variant="primary">Confirm</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

describe('Dialog', () => {
  it('opens from its trigger and closes with Escape, returning focus', async () => {
    const user = userEvent.setup()
    render(<Example />)
    const trigger = screen.getByRole('button', { name: 'Raise level' })
    await user.click(trigger)
    const dialog = screen.getByRole('dialog', { name: 'Raise this page to Confidential?' })
    expect(dialog).toHaveAccessibleDescription('Six members will lose access.')

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })

  it('closes from the close button', async () => {
    const user = userEvent.setup()
    render(<Example />)
    await user.click(screen.getByRole('button', { name: 'Raise level' }))
    await user.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('keeps keyboard focus inside while open', async () => {
    const user = userEvent.setup()
    render(<Example />)
    await user.click(screen.getByRole('button', { name: 'Raise level' }))
    const dialog = screen.getByRole('dialog')
    for (let step = 0; step < 6; step += 1) {
      await user.tab()
      expect(dialog).toContainElement(document.activeElement as HTMLElement)
    }
    await user.tab({ shift: true })
    expect(dialog).toContainElement(document.activeElement as HTMLElement)
  })
})
