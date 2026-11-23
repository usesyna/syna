import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { InfiniteData } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { beginCellEdits, databaseKeys, localCellValue } from '../api'
import { BoardView } from '../board/BoardView'
import { DatabaseContext } from '../context'
import type { DatabaseContextValue } from '../context'
import { DEFAULT_CONFIG } from '../model/types'
import type { GroupKey, Property, QueryGroup, QueryResult, Row } from '../model/types'
import { TableView } from '../table/TableView'
import { ViewControlsContext } from '../viewContext'
import type { ViewControls } from '../viewContext'
import { Toolbar } from './Toolbar'

const properties: Property[] = [
  { id: 'title', name: 'Name', type: 'title', config: {}, deleted_at: null },
  {
    id: 'project',
    name: 'Project',
    type: 'relation',
    config: { database_id: 'projects' },
    deleted_at: null,
  },
]
const alpha = { id: 'alpha', title: 'Alpha project', icon: '🌱' }
const beta = { id: 'beta', title: 'Beta project', icon: null }
const gamma = { id: 'gamma', title: 'Gamma project', icon: null }
const groups: QueryGroup[] = [
  { key: null, count: 0, hidden: false, relation: null },
  ...[alpha, beta, gamma].map((relation) => ({
    key: relation.id,
    count: 1,
    hidden: false,
    relation,
  })),
]
const date = '2026-11-21T10:00:00Z'
const card: Row = {
  id: 'task',
  project_id: 'workspace-project',
  database_id: 'db',
  title: 'Plan work',
  number: null,
  level_rank: 10,
  version: 1,
  icon: null,
  position: 1,
  created_at: date,
  created_by_id: null,
  updated_at: date,
  updated_by_id: null,
  trashed_at: null,
  public_form_submission: false,
  automation_suggestions: {},
  values: { project: [alpha, gamma] },
}

function setup(content: ReactNode, layout: 'table' | 'board', groupBy: GroupKey, canEdit = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const setAdhoc = vi.fn()
  const editCell = vi.fn((row: Row, prop: Property, display: unknown) => {
    beginCellEdits(client, 'db', [{ row, prop, display }])
    return Promise.resolve({ skipped: [] })
  })
  const config = { ...DEFAULT_CONFIG, group_by: groupBy }
  const spec = { group_by: groupBy, search: '', sorts: [] }
  const controls: ViewControls = {
    view: {
      id: 'view',
      database_id: 'db',
      name: 'Projects',
      layout,
      position: 0,
      filter_revision: 0,
      has_missing_properties: false,
      config: {},
      created_at: date,
      updated_at: date,
    },
    config,
    saved: config,
    adhoc: {},
    spec,
    visible: properties,
    setAdhoc,
    saveConfig: vi.fn(),
    setSorts: vi.fn(),
    setFilter: vi.fn(),
    addFilter: vi.fn(),
    filterOpen: false,
    filterSavePending: false,
    setFilterOpen: vi.fn(),
    saveAdhoc: vi.fn(),
    search: '',
  }
  const context = {
    database: { id: 'db', properties },
    project: { id: 'workspace-project' },
    canEdit,
    actions: {
      editCell,
      currentCellValue: (row: Row, prop: Property) => localCellValue(client, row, prop),
    },
    cells: { locale: 'en', userName: () => undefined },
    me: { id: 'editor' },
    learnUsers: () => {},
  } as unknown as DatabaseContextValue
  const seed = (key: GroupKey | undefined, size: number, rows: Row[]) => {
    client.setQueryData<InfiniteData<QueryResult>>(databaseKeys.query('db', spec, key, size), {
      pages: [
        {
          rows,
          total: rows.length,
          next_cursor: null,
          groups,
          users: [],
          chart: null,
          filter_revision: null,
        },
      ],
      pageParams: [null],
    })
  }
  seed(undefined, 1, [card])
  for (const group of groups) {
    seed(group.key, 50, group.key === alpha.id || group.key === gamma.id ? [card] : [])
  }

  render(
    <QueryClientProvider client={client}>
      <Toaster>
        <TooltipProvider>
          <DatabaseContext.Provider value={context}>
            <ViewControlsContext.Provider value={controls}>{content}</ViewControlsContext.Provider>
          </DatabaseContext.Provider>
        </TooltipProvider>
      </Toaster>
    </QueryClientProvider>,
  )
  return { client, editCell, setAdhoc }
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

it('offers relation properties in the group menu', async () => {
  const { setAdhoc } = setup(<Toolbar embedded />, 'table', null)
  const user = userEvent.setup()
  await user.click(screen.getByRole('button', { name: 'Group' }))
  await user.click(screen.getByRole('menuitem', { name: 'Project' }))
  expect(setAdhoc).toHaveBeenCalledWith({ group_by: 'project' })
})

it('renders related row titles and icons in table group headers', () => {
  setup(<TableView scroller={null} />, 'table', 'project')
  const headers = screen.getAllByRole('rowheader')
  const project = headers.find((header) => within(header).queryByText(alpha.title))!
  expect(within(project).getByText(alpha.icon)).toHaveAttribute('aria-hidden', 'true')
  expect(screen.getByRole('button', { name: /No related rows/ })).toBeVisible()
})

it('moves a board card between relation groups and keeps its other links', () => {
  const { client, editCell } = setup(<BoardView />, 'board', 'project', true)
  const filtered = { group_by: 'project', search: 'Plan', sorts: [] }
  const filteredColumn = databaseKeys.query('db', filtered, alpha.id, 50)
  const otherGroup = databaseKeys.query('db', { ...filtered, group_by: 'status' }, alpha.id, 50)
  const columnData = { pages: [{ rows: [card] }], pageParams: [null] }
  client.setQueryData(filteredColumn, columnData)
  client.setQueryData(otherGroup, columnData)
  const column = (name: string) => screen.getByRole('region', { name: new RegExp(name) })
  const taskIn = (name: string) => within(column(name)).getByRole('button', { name: card.title })
  const move = (card: HTMLElement, ...arrows: string[]) => {
    for (const key of [' ', ...arrows, ' ']) fireEvent.keyDown(card, { key })
  }

  expect(within(column(alpha.title)).getByText(alpha.icon)).toBeVisible()
  expect(column('No related rows')).toBeVisible()
  move(taskIn(alpha.title), 'ArrowRight')
  expect(editCell).toHaveBeenLastCalledWith(card, properties[1], [gamma, beta], {
    before_id: null,
    after_id: null,
  })
  expect(within(column(alpha.title)).queryByText(card.title)).toBeNull()
  expect(taskIn(gamma.title)).toBeVisible()
  expect(client.getQueryState(filteredColumn)?.isInvalidated).toBe(true)
  expect(client.getQueryState(otherGroup)?.isInvalidated).toBe(false)

  move(taskIn(beta.title), 'ArrowLeft', 'ArrowLeft')
  expect(editCell).toHaveBeenLastCalledWith(
    expect.objectContaining({ values: { project: [gamma, beta] } }),
    properties[1],
    [gamma],
    { before_id: null, after_id: null },
  )
  expect(within(column('No related rows')).queryByText(card.title)).toBeNull()
  expect(taskIn(gamma.title)).toBeVisible()
})
