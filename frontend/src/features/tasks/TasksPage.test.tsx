import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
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

it('filters readable rows by source and status, opens their editor, and completes the selected row', async () => {
  await i18n.changeLanguage('en')
  const spaces = ['North', 'South'].map(
    (name) =>
      ({ id: name, slug: name.toLowerCase(), name, kind: 'company', role: 'editor' }) as Workspace,
  )
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  client.setQueryData(['me'], { user: { id: 'me', name: 'Ada' }, workspaces: spaces })
  const first: Task = {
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
    status_property: 'shipped',
    complete_status: true,
    previous_status: false,
    schema_version: 7,
    version: 2,
  }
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
          <TasksPage />
        </ShellPageContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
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
  await waitFor(() => expect(screen.queryByText('Confirm venue')).toBeNull())
  expect(writes).toEqual([{ base_version: 2, base_schema_version: 7, values: { shipped: true } }])
})
