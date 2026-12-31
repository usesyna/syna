import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { DatabaseContext } from '../context'
import type { DatabaseContextValue } from '../context'
import type { StatusMove } from '../model/statusRules'
import type { Database, Property } from '../model/types'
import { OptionEditor } from './editors'

const { post } = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  return { ...actual, api: { ...actual.api, POST: post } }
})

const status = {
  id: 'status',
  name: 'Status',
  type: 'status',
  deleted_at: null,
  config: {
    options: [
      { id: 'todo', name: 'To do', color: 'gray', group: 'to_do' },
      { id: 'review', name: 'In review', color: 'blue', group: 'in_progress' },
      { id: 'done', name: 'Done', color: 'green', group: 'complete' },
      { id: 'dropped', name: 'Dropped', color: 'red', group: 'complete' },
    ],
    rules: [
      {
        id: 'send',
        name: 'Send to review',
        from: ['todo'],
        to: 'review',
        when: null,
        who: [],
        required: [],
        set: [],
      },
    ],
  },
} as unknown as Property
// Beside a status with rules, one without.
const stage = {
  ...status,
  id: 'stage',
  name: 'Stage',
  config: { options: status.config.options },
} as unknown as Property
const due = { id: 'due', name: 'Due', type: 'date', config: {}, deleted_at: null } as Property
const move = (option_id: string, patch: Partial<StatusMove> = {}): StatusMove => ({
  property_id: 'status',
  option_id,
  state: 'allowed',
  rule_id: 'send',
  rule: 'Send to review',
  missing: [],
  ...patch,
})

function setup(
  rows: { id: string; value: unknown }[],
  moves: Record<string, StatusMove[]>,
  prop = status,
) {
  post.mockResolvedValue({ data: { rows: moves, start: [] }, response: { ok: true } })
  const onChange = vi.fn()
  const properties = [status, stage, due]
  const context = {
    database: { id: 'db', workspace_id: 'w', properties } as Database,
    propertyById: (id: string) => properties.find((property) => property.id === id),
    members: [],
    actions: {},
    canEdit: true,
  } as unknown as DatabaseContextValue
  const value = rows.length === 1 ? rows[0]!.value : null
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DatabaseContext.Provider value={context}>
        <OptionEditor
          prop={prop}
          value={value}
          getCurrentValue={() => value}
          rows={rows}
          onChange={onChange}
          onClose={() => {}}
        />
      </DatabaseContext.Provider>
    </QueryClientProvider>,
  )
  return onChange
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
  post.mockReset()
})

it('offers only the moves allowed, and says what another one waits for', async () => {
  const onChange = setup([{ id: 'a', value: 'todo' }], {
    a: [move('review'), move('done', { state: 'incomplete', rule: 'Close', missing: ['due'] })],
  })
  const user = userEvent.setup()
  const review = await screen.findByRole('option', { name: /In review/ })
  expect(review).toHaveTextContent('Send to review')
  expect(screen.queryByRole('option', { name: /Dropped/ })).toBeNull()
  const done = screen.getByRole('option', { name: /Done.*Not now: ?Fill in Due first/ })
  await user.click(done)
  expect(onChange).not.toHaveBeenCalled()
  await user.click(review)
  expect(onChange).toHaveBeenCalledWith('review', { close: true })
})

it('does not empty a status that its rules keep', async () => {
  const onChange = setup([{ id: 'a', value: 'todo' }], { a: [move('review')] })
  await screen.findByRole('option', { name: /In review/ })
  await userEvent.setup().click(screen.getByRole('option', { name: /To do/ }))
  expect(onChange).not.toHaveBeenCalled()
})

it('says how many of the rows chosen can go there', async () => {
  setup(
    [
      { id: 'a', value: 'todo' },
      { id: 'b', value: 'done' },
    ],
    { a: [move('review')], b: [] },
  )
  expect(await screen.findByRole('option', { name: /In review/ })).toHaveTextContent(
    '1 of 2 can go there. The others stay.',
  )
  await waitFor(() => expect(post).toHaveBeenCalledOnce())
  expect(post.mock.calls[0]![1]).toMatchObject({ body: { row_ids: ['a', 'b'] } })
})

it('takes a status without rules anywhere, whatever another status has', async () => {
  const onChange = setup([{ id: 'a', value: 'todo' }], { a: [move('review')] }, stage)
  await userEvent.setup().click(await screen.findByRole('option', { name: /Dropped/ }))
  expect(onChange).toHaveBeenCalledWith('dropped', { close: true })
  expect(post).not.toHaveBeenCalled()
})
