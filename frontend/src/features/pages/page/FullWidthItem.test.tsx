import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { Button } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import i18n from '@/i18n'
import { FullWidthItem } from './FullWidthItem'

function Example({
  checked,
  failed,
  onChange,
}: {
  checked: boolean
  failed?: boolean
  onChange: (checked: boolean) => void
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button>Page actions</Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        <FullWidthItem checked={checked} onCheckedChange={onChange} failed={failed} />
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

describe('the Full width item of the page menu', () => {
  it('is a switch that asks for the opposite and leaves the menu open', async () => {
    await i18n.changeLanguage('en')
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<Example checked={false} onChange={onChange} />)

    await user.click(screen.getByRole('button', { name: 'Page actions' }))
    const item = screen.getByRole('menuitemcheckbox', { name: 'Full width' })
    expect(item).toHaveAttribute('aria-checked', 'false')

    await user.click(item)
    expect(onChange).toHaveBeenCalledExactlyOnceWith(true)
    expect(screen.getByRole('menu')).toBeInTheDocument()
  })

  it('shows the state it is given and says calmly when a change was refused', async () => {
    await i18n.changeLanguage('en')
    const user = userEvent.setup()
    const { rerender } = render(<Example checked onChange={() => {}} />)
    await user.click(screen.getByRole('button', { name: 'Page actions' }))
    expect(screen.getByRole('menuitemcheckbox', { name: 'Full width' })).toHaveAttribute(
      'aria-checked',
      'true',
    )
    expect(screen.queryByRole('status')).not.toBeInTheDocument()

    rerender(<Example checked={false} failed onChange={() => {}} />)
    expect(screen.getByRole('status')).toHaveTextContent("The width couldn't be changed")
  })

  it('speaks Italian', async () => {
    await i18n.changeLanguage('it')
    const user = userEvent.setup()
    render(<Example checked={false} onChange={() => {}} />)
    await user.click(screen.getByRole('button', { name: 'Page actions' }))
    expect(screen.getByRole('menuitemcheckbox', { name: 'Larghezza intera' })).toBeInTheDocument()
    await i18n.changeLanguage('en')
  })
})
