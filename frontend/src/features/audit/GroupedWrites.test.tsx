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

it('keeps an open burst mounted when a refresh drops its oldest write', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const { rerender } = render(<Log ids={['third', 'second', 'first']} />)
  await user.click(screen.getByRole('button', { name: 'Import agent made 3 changes' }))
  screen.getByRole('button', { name: 'second' }).focus()
  // A full page: the newest write comes in, the oldest one goes out.
  rerender(<Log ids={['fourth', 'third', 'second']} />)
  expect(screen.getByRole('button', { name: 'Import agent made 3 changes' })).toHaveAttribute(
    'aria-expanded',
    'true',
  )
  expect(screen.getByRole('button', { name: 'second' })).toHaveFocus()
})

it('opens a burst by write, not by an item another write moved elsewhere', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  type Page = { id: string; at: string; agent: string }
  const page = (id: string, at: string, agent: string): Page => ({ id, at, agent })
  function Pages({ pages }: { pages: Page[] }) {
    return (
      <ol>
        <GroupedWrites
          items={pages}
          writerOf={(item) => ({ tokenId: item.agent, name: item.agent })}
          summary={() => 'changes'}
          eventKey={(item) => `${item.id}@${item.at}`}
        >
          {(item) => <li key={item.id}>{item.id}</li>}
        </GroupedWrites>
      </ol>
    )
  }
  const { rerender } = render(
    <Pages
      pages={[
        page('a', '1', 'Import'),
        page('b', '1', 'Import'),
        page('c', '1', 'Review'),
        page('d', '1', 'Review'),
      ]}
    />,
  )
  await user.click(screen.getByRole('button', { name: 'Import made 2 changes' }))
  // Review edits page a again: its earlier write by Import is gone from the list.
  rerender(
    <Pages
      pages={[
        page('a', '2', 'Review'),
        page('c', '1', 'Review'),
        page('d', '1', 'Review'),
        page('b', '1', 'Import'),
      ]}
    />,
  )
  expect(screen.getByRole('button', { name: 'Review made 3 changes' })).toHaveAttribute(
    'aria-expanded',
    'false',
  )
})
