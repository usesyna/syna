import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { dueBucket } from './group'
import type { Task } from './group'
import { TasksPage } from './TasksPage'

it('uses local calendar days through the seventh day, including a month boundary', () => {
  const days = ['2026-11-28', '2026-11-29', '2026-12-06', '2026-12-07', null]
  expect(days.map((day) => dueBucket(day, '2026-11-29'))).toEqual([
    'overdue',
    'today',
    'week',
    'later',
    'undated',
  ])
})

afterEach(() => vi.unstubAllGlobals())

const spaces = ['North', 'South'].map(
  (name) =>
    ({ id: name, slug: name.toLowerCase(), name, kind: 'company', role: 'editor' }) as Workspace,
)

function renderTasks() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  client.setQueryData(['me'], { user: { id: 'me', name: 'Ada' }, workspaces: spaces })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ShellPageContext.Provider
          value={{
            workspace: spaces[0]!,
            allWorkspaces: true,
            setTitle: () => {},
            topBarSlots: { actions: null, level: null, presence: null },
          }}
        >
          <Toaster>
            <TasksPage />
          </Toaster>
        </ShellPageContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function taskRow(overrides: Partial<Task> = {}): Task {
  return {
    id: 'a',
    title: 'Book venue',
    database_id: 'tracker',
    database_title: 'Tracker',
    workspace_id: 'North',
    project_id: 'one',
    project_slug: 'one',
    project_name: 'Launch',
    due: null,
    updated_at: '2026-01-01',
    status_name: 'Open',
    status: null,
    status_property: 'shipped',
    complete_status: true,
    previous_status: false,
    schema_version: 7,
    version: 2,
    ...overrides,
  }
}

it('filters readable rows by source and status, opens their editor, and completes the selected row', async () => {
  await i18n.changeLanguage('en')
  const first = taskRow()
  let tasks: Task[] = [
    first,
    { ...first, id: 'b', title: 'Confirm venue', status_name: 'Ready' },
    {
      ...first,
      id: 'c',
      title: 'Read proposal',
      workspace_id: 'South',
      project_id: 'two',
      database_id: 'crm',
      complete_status: null,
    },
  ]
  const writes: unknown[] = []
  vi.stubGlobal('fetch', async (req: Request) => {
    const url = new URL(req.url)
    if (url.pathname === '/api/v1/me/tasks/counts')
      return Response.json(tasks.map((task) => ({ ...task, bucket: 'undated', count: 1 })))
    if (req.method === 'GET') {
      expect(url.pathname).toBe('/api/v1/me/tasks/feed')
      expect(url.searchParams.get('limit')).toBe('50')
      return Response.json({
        tasks: tasks.filter((task) =>
          (['workspace_id', 'project_id', 'database_id', 'status_name'] as const).every(
            (key) => !url.searchParams.has(key) || url.searchParams.get(key) === task[key],
          ),
        ),
        revision: String(tasks.length),
        next_cursor: null,
      })
    }
    writes.push(await req.json())
    tasks = tasks.filter((row) => !req.url.endsWith('/' + row.id))
    return Response.json({ version: 3 })
  })
  renderTasks()
  expect(await screen.findByRole('checkbox', { name: 'Mark Read proposal done' })).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'North' }))
  expect(screen.queryByText('Read proposal')).toBeNull()
  fireEvent.change(screen.getByLabelText('All projects'), { target: { value: 'one' } })
  fireEvent.change(screen.getByLabelText('All databases'), { target: { value: 'tracker' } })
  fireEvent.change(screen.getByLabelText('All statuses'), { target: { value: 'Ready' } })
  expect(screen.queryByText('Book venue')).toBeNull()
  expect(await screen.findByRole('link', { name: /Confirm venue/ })).toHaveAttribute(
    'href',
    '/w/north/p/one/pages/b',
  )
  fireEvent.click(screen.getByRole('radio', { name: 'By database' }))
  expect(screen.getByRole('heading', { name: /Tracker/ })).toBeVisible()
  fireEvent.change(screen.getByLabelText('All statuses'), { target: { value: '' } })
  await screen.findByRole('link', { name: /Book venue/ })
  fireEvent.keyDown(document, { key: 'j' })
  fireEvent.keyDown(document, { key: 'x' })
  expect(screen.queryByText('Confirm venue')).toBeNull()
  await waitFor(() =>
    expect(writes).toEqual([
      { base_version: 2, base_schema_version: 7, values: { shipped: true } },
    ]),
  )
})

it.each([
  // Only another status of the database has rules: this one goes anywhere.
  { ruled: false, moves: [['approval', 'wait']], open: ['In attesa', 'Fatto'] },
  {
    ruled: true,
    moves: [
      ['approval', 'wait'],
      ['stage', 'done'],
    ],
    open: ['Fatto'],
  },
  // None of its rules leads on from here.
  { ruled: true, moves: [['approval', 'wait']], open: [] },
])('offers the changes the rules of this very status allow: %o', async ({ ruled, moves, open }) => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const options = [
    { id: 'todo', name: 'Da fare', color: 'default', completes_task: false },
    { id: 'wait', name: 'In attesa', color: 'blue', completes_task: false },
    { id: 'done', name: 'Fatto', color: 'green', completes_task: true },
  ]
  const task = taskRow({
    status_name: 'Da fare',
    status: { property_id: 'stage', value: 'todo', options, editable: true, ruled },
  })
  let asked = 0
  vi.stubGlobal('fetch', async (req: Request) => {
    const { pathname } = new URL(req.url)
    if (pathname === '/api/v1/databases/tracker/rows/moves') {
      asked += 1
      const own = moves.map(([property_id, option_id]) => ({
        property_id,
        option_id,
        state: 'allowed',
        rule_id: 'r',
        rule: 'Go on',
        missing: [],
      }))
      return Response.json({ rows: { [task.id]: own }, start: [] })
    }
    if (pathname === '/api/v1/me/tasks/counts')
      return Response.json([{ ...task, bucket: 'undated', count: 1 }])
    return Response.json({ tasks: [task], revision: '1', next_cursor: null })
  })
  renderTasks()
  await user.click(
    await screen.findByRole('button', { name: 'Change status for Book venue (Da fare)' }),
  )
  await act(() => new Promise((done) => setTimeout(done, 50)))
  const free = screen
    .getAllByRole('menuitemradio')
    .filter((item) => item.getAttribute('aria-disabled') !== 'true')
  expect(free.map((item) => item.textContent)).toEqual(['Da fare', ...open])
  // Nothing to ask of a status without rules.
  expect(asked).toBe(ruled ? 1 : 0)
})

it('changes a select status by keyboard, rolls back a failed change, and undoes completion', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const options = [
    { id: 'todo', name: 'Da fare', color: 'default', completes_task: false },
    { id: 'wait', name: 'In attesa', color: 'blue', completes_task: false },
    { id: 'review', name: 'Da verificare', color: 'yellow', completes_task: false },
    { id: 'done', name: 'Fatto', color: 'green', completes_task: true },
  ]
  let task = taskRow({
    status_name: 'Da fare',
    status: { property_id: 'stage', value: 'todo', options, editable: true, ruled: false },
    status_property: 'stage',
    complete_status: 'done',
    previous_status: 'todo',
  })
  const writes: unknown[] = []
  let failWrite: (() => void) | undefined
  vi.stubGlobal('fetch', async (req: Request) => {
    const visible = task.previous_status === 'done' ? [] : [task]
    if (new URL(req.url).pathname === '/api/v1/me/tasks/counts')
      return Response.json(visible.map((row) => ({ ...row, bucket: 'undated', count: 1 })))
    if (req.method === 'GET')
      return Response.json({ tasks: visible, revision: String(task.version), next_cursor: null })
    const body = await req.json()
    writes.push(body)
    const option = options.find((item) => item.id === body.values.stage)!
    if (option.id === 'review') {
      return new Promise<Response>((resolve) => {
        failWrite = () => resolve(Response.json({ detail: 'Stale version' }, { status: 409 }))
      })
    }
    task = {
      ...task,
      version: task.version + 1,
      status: { ...task.status!, value: option.id },
      status_name: option.name,
      previous_status: option.id,
    }
    return Response.json({ version: task.version })
  })
  renderTasks()
  const trigger = await screen.findByRole('button', {
    name: 'Change status for Book venue (Da fare)',
  })
  act(() => trigger.focus())
  await user.keyboard('{Enter}')
  const items = await screen.findAllByRole('menuitemradio')
  expect(items.map((item) => item.textContent)).toEqual(options.map((option) => option.name))
  expect(items[0]).toHaveAttribute('aria-checked', 'true')
  expect(within(items[1]!).getByText('In attesa').parentElement).toHaveClass('bg-info-soft')
  await user.keyboard('{Home}{ArrowDown}{Enter}')
  await screen.findByText('Task status updated')
  const updated = screen.getByRole('button', { name: 'Change status for Book venue (In attesa)' })
  expect(updated).toHaveFocus()

  await user.click(updated)
  await user.click(screen.getByRole('menuitemradio', { name: 'Da verificare' }))
  expect(
    screen.getByRole('button', { name: 'Change status for Book venue (Da verificare)' }),
  ).toBeVisible()
  await waitFor(() => expect(failWrite).toBeDefined())
  failWrite!()
  await screen.findByText('Could not update the task status')
  expect(
    screen.getByRole('button', { name: 'Change status for Book venue (In attesa)' }),
  ).toBeVisible()

  // A task with states has no checkbox: X completes it from the keyboard.
  expect(screen.queryByRole('checkbox', { name: 'Mark Book venue done' })).toBeNull()
  screen.getByRole('link', { name: /Book venue/ }).focus()
  await user.keyboard('x')
  expect(screen.queryByRole('link', { name: /Book venue/ })).toBeNull()
  const completed = await screen.findByText('Task completed')
  await user.click(within(completed.closest('li')!).getByRole('button', { name: 'Undo' }))
  expect(
    await screen.findByRole('button', { name: 'Change status for Book venue (In attesa)' }),
  ).toBeVisible()
  expect(writes).toEqual([
    { base_version: 2, base_schema_version: 7, values: { stage: 'wait' } },
    { base_version: 3, base_schema_version: 7, values: { stage: 'review' } },
    { base_version: 3, base_schema_version: 7, values: { stage: 'done' } },
    { base_version: 4, base_schema_version: 7, values: { stage: 'wait' } },
  ])
})
