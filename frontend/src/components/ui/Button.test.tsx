import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Plus } from 'lucide-react'
import { describe, expect, it, vi } from 'vitest'
import { Button, IconButton } from './Button'
import { TooltipProvider } from './Tooltip'

describe('Button', () => {
  it('maps each variant to its token classes', () => {
    render(
      <>
        <Button variant="primary">Save</Button>
        <Button variant="secondary">Cancel</Button>
        <Button variant="ghost">Filter</Button>
        <Button variant="destructive">Delete</Button>
      </>,
    )
    expect(screen.getByRole('button', { name: 'Save' })).toHaveClass('bg-secondary')
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveClass('border-border-control')
    expect(screen.getByRole('button', { name: 'Filter' })).toHaveClass('text-fg-muted')
    expect(screen.getByRole('button', { name: 'Delete' })).toHaveClass('bg-danger')
  })

  it('defaults to type button so it never submits a form by accident', () => {
    render(<Button>Open</Button>)
    expect(screen.getByRole('button', { name: 'Open' })).toHaveAttribute('type', 'button')
  })

  it('does not fire clicks while disabled', async () => {
    const onClick = vi.fn()
    render(
      <Button disabled onClick={onClick}>
        Save
      </Button>,
    )
    const button = screen.getByRole('button', { name: 'Save' })
    expect(button).toBeDisabled()
    await userEvent.click(button)
    expect(onClick).not.toHaveBeenCalled()
  })

  it('marks itself busy and ignores clicks while loading', async () => {
    const onClick = vi.fn()
    render(
      <Button loading onClick={onClick}>
        Saving
      </Button>,
    )
    const button = screen.getByRole('button', { name: 'Saving' })
    expect(button).toHaveAttribute('aria-busy', 'true')
    button.click()
    expect(onClick).not.toHaveBeenCalled()
  })

  it('gives icon-only buttons an accessible name', () => {
    render(
      <TooltipProvider>
        <IconButton label="New page" icon={<Plus aria-hidden />} />
      </TooltipProvider>,
    )
    expect(screen.getByRole('button', { name: 'New page' })).toBeInTheDocument()
  })
})
