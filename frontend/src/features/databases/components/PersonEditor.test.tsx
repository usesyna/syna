import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import type { Property } from '../model/types'
import { PersonEditor } from './editors'

const luca = {
  id: 'invite-1',
  state: 'pending',
  email: 'luca@partner.example',
  user_id: null,
}
const gone = { id: 'invite-2', state: 'invited', email: null, user_id: null }

vi.mock('../context', () => ({
  useDatabaseContext: () => ({
    invitedPeople: [luca],
    cells: {
      locale: 'en',
      userName: (id: string) => (id === luca.id ? luca.email : 'Invited person'),
      invited: (id: string) => [luca, gone].find((person) => person.id === id),
    },
    me: { id: 'maya', name: 'Maya Chen' },
    members: [
      { user_id: 'maya', name: 'Maya Chen', email: 'maya@example.com' },
      { user_id: 'first', name: 'Daniel Okafor', email: 'daniel@example.com' },
      { user_id: 'second', name: 'Daniel Okafor', email: 'reader@example.com' },
    ],
  }),
}))

const owner: Property = { id: 'owner', name: 'Owner', type: 'person', config: {}, deleted_at: null }

it('tells two people with the same name apart by email and assigns the one chosen', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const change = vi.fn()
  render(<PersonEditor prop={owner} value={[]} onChange={change} onClose={vi.fn()} />)

  await user.type(screen.getByRole('combobox'), 'Daniel')
  const [first, second] = screen.getAllByRole('option')
  expect(first).toHaveTextContent('Daniel Okafordaniel@example.com')
  expect(second).toHaveTextContent('Daniel Okaforreader@example.com')
  await user.click(screen.getByRole('option', { name: /reader@example.com/ }))
  expect(change).toHaveBeenLastCalledWith(['second'])

  await user.type(screen.getByRole('combobox'), 'reader@')
  expect(screen.getAllByRole('option')).toHaveLength(1)
})

it('offers the people invited in a group of their own, waiting', async () => {
  await i18n.changeLanguage('it')
  const user = userEvent.setup()
  const change = vi.fn()
  render(<PersonEditor prop={owner} value={['maya']} onChange={change} onClose={vi.fn()} />)

  const group = screen.getByRole('group', { name: 'Invitati' })
  expect(within(group).getByRole('option')).toHaveTextContent('luca@partner.exampleIn attesa')
  await user.type(screen.getByRole('combobox'), 'partner')
  expect(screen.getAllByRole('option')).toHaveLength(1)
  await user.keyboard('{Enter}')
  expect(change).toHaveBeenLastCalledWith(['maya', luca.id])
})

it('lets who does not see the address take the person off', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const change = vi.fn()
  render(<PersonEditor prop={owner} value={[gone.id]} onChange={change} onClose={vi.fn()} />)
  await user.click(screen.getByRole('button', { name: 'Remove Invited person' }))
  expect(change).toHaveBeenLastCalledWith([])
})
