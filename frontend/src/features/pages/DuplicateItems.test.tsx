import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import { Button } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import i18n from '@/i18n'
import type { PageKind } from './api'
import { DuplicateItems } from './DuplicateItems'

beforeAll(async () => {
  await i18n.changeLanguage('en')
})

async function openMenu(page: { kind: PageKind; has_children?: boolean }) {
  const onDuplicate = vi.fn()
  const user = userEvent.setup()
  render(
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button>Actions</Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        <DuplicateItems page={page} onDuplicate={onDuplicate} />
      </DropdownMenuContent>
    </DropdownMenu>,
  )
  await user.click(screen.getByRole('button', { name: 'Actions' }))
  return { onDuplicate, user }
}

describe('DuplicateItems', () => {
  it('offers the page alone when nothing is under it', async () => {
    const { onDuplicate, user } = await openMenu({ kind: 'doc', has_children: false })
    expect(screen.queryByRole('menuitem', { name: 'Duplicate with sub-pages' })).toBeNull()
    await user.click(screen.getByRole('menuitem', { name: 'Duplicate' }))
    expect(onDuplicate).toHaveBeenCalledWith(false)
  })

  it('offers the sub-pages too when there are some', async () => {
    const { onDuplicate, user } = await openMenu({ kind: 'doc', has_children: true })
    await user.click(screen.getByRole('menuitem', { name: 'Duplicate with sub-pages' }))
    expect(onDuplicate).toHaveBeenCalledWith(true)
  })

  it('names the rows of a database', async () => {
    await openMenu({ kind: 'database', has_children: true })
    expect(screen.getByRole('menuitem', { name: 'Duplicate with rows' })).toBeInTheDocument()
  })

  it('offers nothing for what cannot be copied', async () => {
    const onDuplicate = vi.fn()
    const { container } = render(
      <DuplicateItems page={{ kind: 'whiteboard' }} onDuplicate={onDuplicate} />,
    )
    expect(container).toBeEmptyDOMElement()
  })
})
