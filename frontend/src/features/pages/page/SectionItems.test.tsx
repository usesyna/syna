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
import { BacklinksItem, SubpagesItem } from './SectionItems'

function Example({
  subpages,
  backlinks,
  failed,
  onSubpages,
  onBacklinks,
}: {
  subpages: boolean
  backlinks: boolean
  failed?: 'subpages' | 'backlinks'
  onSubpages: (checked: boolean) => void
  onBacklinks: (checked: boolean) => void
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button>Page actions</Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        <SubpagesItem
          checked={subpages}
          onCheckedChange={onSubpages}
          failed={failed === 'subpages'}
        />
        <BacklinksItem
          checked={backlinks}
          onCheckedChange={onBacklinks}
          failed={failed === 'backlinks'}
        />
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

describe('the section switches of the page menu', () => {
  it('are two switches that each ask for the opposite and leave the menu open', async () => {
    await i18n.changeLanguage('en')
    const user = userEvent.setup()
    const onSubpages = vi.fn()
    const onBacklinks = vi.fn()
    render(<Example subpages backlinks={false} onSubpages={onSubpages} onBacklinks={onBacklinks} />)

    await user.click(screen.getByRole('button', { name: 'Page actions' }))
    const subpages = screen.getByRole('menuitemcheckbox', { name: 'Show sub-pages' })
    const backlinks = screen.getByRole('menuitemcheckbox', { name: 'Show backlinks' })
    expect(subpages).toHaveAttribute('aria-checked', 'true')
    expect(backlinks).toHaveAttribute('aria-checked', 'false')

    await user.click(subpages)
    expect(onSubpages).toHaveBeenCalledExactlyOnceWith(false)
    expect(onBacklinks).not.toHaveBeenCalled()
    await user.click(backlinks)
    expect(onBacklinks).toHaveBeenCalledExactlyOnceWith(true)
    expect(screen.getByRole('menu')).toBeInTheDocument()
  })

  it('say calmly, under the one that failed, that a change was refused', async () => {
    await i18n.changeLanguage('en')
    const user = userEvent.setup()
    const { rerender } = render(
      <Example subpages backlinks onSubpages={() => {}} onBacklinks={() => {}} />,
    )
    await user.click(screen.getByRole('button', { name: 'Page actions' }))
    expect(screen.queryByRole('status')).not.toBeInTheDocument()

    rerender(
      <Example
        subpages
        backlinks
        failed="backlinks"
        onSubpages={() => {}}
        onBacklinks={() => {}}
      />,
    )
    expect(screen.getByRole('status')).toHaveTextContent("The change couldn't be saved")
  })

  it('speak Italian', async () => {
    await i18n.changeLanguage('it')
    const user = userEvent.setup()
    render(<Example subpages backlinks onSubpages={() => {}} onBacklinks={() => {}} />)
    await user.click(screen.getByRole('button', { name: 'Page actions' }))
    expect(screen.getByRole('menuitemcheckbox', { name: 'Mostra sottopagine' })).toBeInTheDocument()
    expect(
      screen.getByRole('menuitemcheckbox', { name: 'Mostra collegamenti' }),
    ).toBeInTheDocument()
    await i18n.changeLanguage('en')
  })
})
