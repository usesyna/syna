import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import i18n from '@/i18n'
import { databaseKeys } from '../api'
import { peopleKeys } from '@/features/people/api'
import { RowPast } from './RowPast'

const get = vi.hoisted(() => vi.fn())
vi.mock('@/api/client', async (original) => ({
  ...(await original<typeof import('@/api/client')>()),
  api: { GET: get },
}))

const change = (id: string, fields: object) => ({
  id,
  changed_at: '2021-03-04T09:30:00Z',
  author_id: null,
  author_name: null,
  items: [{ field: 'Status', property_id: null, old: 'To Do', new: 'Done' }],
  ...fields,
})

function show(hasChanges: boolean, pages: object[] = []) {
  for (const page of pages) {
    get.mockResolvedValueOnce({ data: page, response: new Response() })
  }
  const client = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false } },
  })
  client.setQueryData(databaseKeys.row('r1'), {
    id: 'r1',
    database_id: 'db',
    has_changes: hasChanges,
  })
  client.setQueryData(databaseKeys.detail('db'), {
    properties: [{ id: 'due', name: 'Due date' }],
  })
  client.setQueryData(peopleKeys.members('w1'), [{ user_id: 'ada', name: 'Ada' }])
  const { container } = render(
    <QueryClientProvider client={client}>
      <RowPast workspace={{ id: 'w1', kind: 'team' } as unknown as Workspace} rowId="r1" />
    </QueryClientProvider>,
  )
  return container
}

beforeEach(async () => {
  get.mockReset()
  await i18n.changeLanguage('en')
})

it('says nothing of a row that came without a history', () => {
  const container = show(false)
  expect(container).toBeEmptyDOMElement()
  expect(get).not.toHaveBeenCalled()
})

it('asks for the history when it is opened, a page at a time', async () => {
  const user = userEvent.setup()
  show(true, [
    {
      changes: [
        change('c3', { author_id: 'ada' }),
        change('c2', {
          author_name: 'Charles B',
          items: [
            { field: 'Notes', property_id: null, old: null, new: '<b>Draft</b>' },
            { field: 'duedate', property_id: 'due', old: '1 May', new: null },
          ],
        }),
      ],
      next_before: 'c2',
    },
    { changes: [change('c1', {})], next_before: null },
  ])
  expect(get).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'What changed before the import' }))
  expect(await screen.findByText('Ada')).toBeVisible()
  expect(screen.getByText('Charles B, from the import')).toBeVisible()
  const items = screen.getAllByRole('listitem').map((item) => item.textContent)
  expect(items).toContain('Status: from To Do to Done')
  // The words of a source are never read as markup.
  expect(items).toContain('Notes: <b>Draft</b>')
  expect(items).toContain('Due date: emptied, it was 1 May')

  await user.click(screen.getByRole('button', { name: 'Show earlier changes' }))
  expect(await screen.findByText('Somebody the import does not name')).toBeVisible()
  expect(get).toHaveBeenLastCalledWith(
    '/api/v1/database-rows/{row_id}/changes',
    expect.objectContaining({ params: { path: { row_id: 'r1' }, query: { before: 'c2' } } }),
  )
  expect(screen.queryByRole('button', { name: 'Show earlier changes' })).toBeNull()
})

it('cuts a long text until somebody asks for it', async () => {
  const user = userEvent.setup()
  const text = `${'word '.repeat(60)}end`
  show(true, [
    {
      changes: [
        change('c1', {
          items: [{ field: 'Description', property_id: null, old: null, new: text }],
        }),
      ],
      next_before: null,
    },
  ])
  await user.click(screen.getByRole('button', { name: 'What changed before the import' }))
  const whole = await screen.findByRole('button', { name: 'Show all of it' })
  expect(screen.queryByText(/end/)).toBeNull()
  await user.click(whole)
  expect(screen.getByText(/end/)).toBeVisible()
})
