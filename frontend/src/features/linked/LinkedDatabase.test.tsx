import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { refusal, showLinked } from './testLinked'

const database = {
  id: 'd1',
  title: 'Plots',
  icon: null,
  workspace_id: 'w1',
  project_id: 'p1',
  level_rank: 0,
  breadcrumbs: [],
  can_edit: true,
  properties: [
    { id: 'title', name: 'Name', type: 'title', options: [], editable: true },
    { id: 'note', name: 'Note', type: 'text', options: [], editable: true },
  ],
  views: [
    { id: 'v1', name: 'Open' },
    { id: 'v2', name: 'Done' },
  ],
}
const row = (id: string, title: string, version = 1) => ({
  id,
  database_id: 'd1',
  title,
  icon: null,
  level_rank: 0,
  version,
  cells: { note: { text: 'south wall' } },
  people: {},
})
const rows = (...list: object[]) => ({ rows: list, total: list.length, next_cursor: null })
const ROWS = 'GET linked-servers/s1/databases/d1/rows'

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

it('asks for the rows of the view it says it shows', async () => {
  const { asked } = showLinked('databases/d1', {
    'GET linked-servers/s1/databases/d1': database,
    [ROWS]: rows(row('r1', 'Plot 1')),
  })
  await screen.findByRole('button', { name: 'Plot 1' })
  expect(screen.getByRole('combobox', { name: 'View' })).toHaveValue('v1')
  const views = asked
    .filter((call) => call.path.endsWith('/rows'))
    .map((c) => c.query.get('view_id'))
  expect(views).toEqual(['v1'])
})

it('shows no row of one view under the name of another', async () => {
  let done: (answer: unknown) => void = () => {}
  showLinked('databases/d1', {
    'GET linked-servers/s1/databases/d1': database,
    [ROWS]: (url: URL) =>
      url.searchParams.get('view_id') === 'v2'
        ? new Promise((resolve) => (done = resolve))
        : rows(row('r1', 'Plot 1')),
  })
  await screen.findByRole('button', { name: 'Plot 1' })
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'View' }), 'v2')
  expect(screen.queryByRole('button', { name: 'Plot 1' })).not.toBeInTheDocument()
  done(rows(row('r2', 'Plot 2')))
  expect(await screen.findByRole('button', { name: 'Plot 2' })).toBeInTheDocument()
})

it('keeps what was typed when the row changed there and left the list', async () => {
  let list = rows(row('r1', 'Plot 1'))
  showLinked('databases/d1', {
    'GET linked-servers/s1/databases/d1': database,
    [ROWS]: () => list,
    'PATCH linked-servers/s1/rows/r1': () => {
      list = rows()
      return refusal(409, 'linked.refused')
    },
    'GET linked-servers/s1/rows/r1': row('r1', 'Plot 1, leeks', 2),
  })
  await userEvent.click(await screen.findByRole('button', { name: 'Plot 1' }))
  const dialog = screen.getByRole('dialog')
  const title = within(dialog).getByRole('textbox', { name: 'Name' })
  await userEvent.clear(title)
  await userEvent.type(title, 'Plot 1, beans')
  await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
  await screen.findByText('No rows')
  expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('Plot 1, beans')
  const now = await screen.findByRole('button', { name: 'See the row as it is now' })
  await waitFor(() => expect(now).toBeEnabled())
  await userEvent.click(now)
  expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('Plot 1, leeks')
})
