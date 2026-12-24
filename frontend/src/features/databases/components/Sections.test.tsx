import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { RowNavigationContext, useViewRowOrder } from '../row/navigation'
import { Sections } from './Sections'

vi.mock('../context', () => ({
  useCanAddRows: () => false,
  useDatabaseContext: () => ({
    database: { id: 'db', properties: [{ id: 'stage', type: 'select', config: { options: [] } }] },
    me: { id: 'me' },
    cells: {},
    learnUsers: () => {},
  }),
}))
vi.mock('../viewContext', () => {
  const spec = { group_by: 'stage' }
  return { useViewControls: () => ({ spec, config: { group_order: [], hidden_groups: [] } }) }
})
vi.mock('../api', async (importOriginal) => {
  const original = await importOriginal<typeof import('../api')>()
  const data = {
    pages: [
      {
        groups: [
          { key: 'a', count: 1 },
          { key: 'b', count: 1 },
        ],
        rows: [{ id: 'row' }],
        users: [],
      },
    ],
  }
  return { ...original, useRows: () => ({ data }) }
})

it('keeps navigation registered with an empty list after the last group collapses', () => {
  function View() {
    const navigation = useViewRowOrder()
    return (
      <RowNavigationContext.Provider value={navigation.reportRows}>
        <output>{JSON.stringify([navigation.registered, navigation.queries.length])}</output>
        <Sections render={() => null} skeleton={null} />
      </RowNavigationContext.Provider>
    )
  }
  render(<View />)
  const [first, second] = screen.getAllByRole('button')
  expect(screen.getByRole('status')).toHaveTextContent('[true,2]')
  fireEvent.click(first!)
  expect(screen.getByRole('status')).toHaveTextContent('[true,1]')
  fireEvent.click(second!)
  expect(screen.getByRole('status')).toHaveTextContent('[true,0]')
  fireEvent.click(first!)
  expect(screen.getByRole('status')).toHaveTextContent('[true,1]')
})
