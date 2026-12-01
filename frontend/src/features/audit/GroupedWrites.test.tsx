import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it } from 'vitest'
import i18n from '@/i18n'
import { GroupedWrites } from './GroupedWrites'

const agent = { tokenId: 'one', name: 'Import agent' }

function Log({ ids }: { ids: string[] }) {
  return (
    <ol>
      <GroupedWrites
        items={ids.map((id) => ({ id }))}
        writerOf={() => agent}
        summary={() => 'changes'}
      >
        {(item) => (
          <li key={item.id}>
            <button type="button">{item.id}</button>
          </li>
        )}
      </GroupedWrites>
    </ol>
  )
}

it('keeps an open burst open and focused when a newer write arrives on top', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const { rerender } = render(<Log ids={['second', 'first']} />)
  await user.click(screen.getByRole('button', { name: 'Import agent made 2 changes' }))
  const first = screen.getByRole('button', { name: 'first' })
  first.focus()
  rerender(<Log ids={['third', 'second', 'first']} />)
  const toggle = screen.getByRole('button', { name: 'Import agent made 3 changes' })
  expect(toggle).toHaveAttribute('aria-expanded', 'true')
  expect(screen.getByRole('button', { name: 'first' })).toHaveFocus()
  await user.click(toggle)
  expect(screen.queryByRole('button', { name: 'first' })).toBeNull()
})
