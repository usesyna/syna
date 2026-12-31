import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { DatabaseContext } from '../context'
import type { DatabaseContextValue } from '../context'
import type { StatusRule } from '../model/statusRules'
import type { Database, Property } from '../model/types'
import { StatusRulesDialog } from './StatusRulesDialog'

vi.mock('@/features/people/groups', async (original) => ({
  ...(await original<typeof import('@/features/people/groups')>()),
  useGroups: () => ({ data: [{ id: 'qa', name: 'QA' }] }),
}))

const send: StatusRule = {
  id: 'send',
  name: 'Send to review',
  from: ['todo'],
  to: 'review',
  when: null,
  who: [{ kind: 'user', id: null, hidden: true }],
  required: ['due'],
  set: [],
}

function setup(role: 'admin' | 'editor', rules: StatusRule[]) {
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
      ],
      rules,
    },
  } as unknown as Property
  const properties = [
    { id: 'title', name: 'Name', type: 'title', config: {}, deleted_at: null },
    status,
    { id: 'due', name: 'Due', type: 'date', config: {}, deleted_at: null },
    { id: 'owner', name: 'Owner', type: 'person', config: {}, deleted_at: null },
  ] as Property[]
  const updateProperty = vi.fn().mockResolvedValue(true)
  const context = {
    database: { id: 'db', workspace_id: 'w', properties } as Database,
    workspace: { id: 'w' },
    project: { id: 'project', role },
    propertyById: (id: string) => properties.find((property) => property.id === id),
    members: [{ user_id: 'sara', name: 'Sara', status: 'active' }],
    actions: { updateProperty },
    canEdit: true,
  } as unknown as DatabaseContextValue
  const onClose = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TooltipProvider>
        <DatabaseContext.Provider value={context}>
          <StatusRulesDialog prop={status} onClose={onClose} />
        </DatabaseContext.Provider>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return { updateProperty, onClose }
}

beforeEach(() => i18n.changeLanguage('en'))

it('writes a move with who can make it, what it asks for and what it writes', async () => {
  const user = userEvent.setup()
  const { updateProperty, onClose } = setup('admin', [send])
  await user.click(screen.getByRole('button', { name: 'Add a move' }))
  const save = screen.getByRole('button', { name: 'Save the moves' })
  expect(save).toBeDisabled()
  await user.type(screen.getByRole('textbox', { name: 'Name of the move' }), 'Close')
  await user.selectOptions(screen.getByRole('combobox', { name: 'From: Add a status…' }), 'review')
  await user.selectOptions(screen.getByRole('combobox', { name: 'To' }), 'done')
  const who = screen.getByRole('combobox', { name: 'Who can make it: Add who can…' })
  await user.selectOptions(who, 'QA')
  await user.selectOptions(who, 'who is in Owner')
  const asks = screen.getByRole('combobox', { name: 'Filled in first: Add a property…' })
  await user.selectOptions(asks, 'Due')
  const writes = screen.getByRole('combobox', { name: 'Writes by itself: Add a property…' })
  await user.selectOptions(writes, 'Owner')
  expect(screen.getByRole('combobox', { name: 'What it writes in Owner' })).toHaveDisplayValue(
    'Who makes the move',
  )
  await user.click(save)
  await waitFor(() => expect(onClose).toHaveBeenCalled())
  const [, { config }] = updateProperty.mock.calls[0] as [
    Property,
    { config: { rules: StatusRule[]; options: unknown[] } },
  ]
  expect(config.options).toHaveLength(3)
  // The one that was there goes back as it came, with whom this admin does not know of.
  expect(JSON.parse(JSON.stringify(config.rules))).toEqual([
    send,
    {
      name: 'Close',
      from: ['review'],
      to: 'done',
      when: null,
      who: [
        { kind: 'group', id: 'qa' },
        { kind: 'person', property_id: 'owner' },
      ],
      required: ['due'],
      set: [{ property_id: 'owner', source: 'mover' }],
    },
  ])
})

it('keeps who a move is for when the admin does not know of them', async () => {
  const user = userEvent.setup()
  setup('admin', [send])
  await user.click(screen.getByRole('button', { name: /Send to review.*To do/, expanded: false }))
  expect(
    screen.getByText(/This move is for someone you don't know of\. .* stay as they are\./),
  ).toBeVisible()
  expect(screen.queryByRole('combobox', { name: /Who can make it/ })).toBeNull()
})

it('starts from the order of the options', async () => {
  const user = userEvent.setup()
  const { updateProperty } = setup('admin', [])
  await user.click(screen.getByRole('button', { name: 'Follow the order of the options' }))
  await user.click(screen.getByRole('button', { name: 'Save the moves' }))
  const { rules } = updateProperty.mock.calls[0]![1].config as { rules: StatusRule[] }
  expect(rules.map(({ name, from, to }) => [name, from, to])).toEqual([
    ['Start', ['none'], 'todo'],
    ['Move to In review', ['todo'], 'review'],
    ['Move to Done', ['review'], 'done'],
  ])
})

it('is only to read for who does not administer the project', () => {
  setup('editor', [send])
  const dialog = screen.getByRole('dialog')
  expect(within(dialog).getByText('Send to review')).toBeVisible()
  expect(within(dialog).getByText(/Asks for Due/)).toBeVisible()
  expect(within(dialog).queryByRole('button', { name: /Add a move|Save|Remove/ })).toBeNull()
})
