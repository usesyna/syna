import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import type { Property } from '../model/types'
import { PersonEditor } from './editors'

vi.mock('../context', () => ({
  useDatabaseContext: () => ({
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
