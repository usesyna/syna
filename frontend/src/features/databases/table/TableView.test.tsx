import { useState } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { InfiniteData } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Schemas } from '@/api/client'
import { uploadAttachment } from '@/features/pages/page/upload'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { deferred } from '@/test-utils'
import { databaseKeys } from '../api'
import { placePerson } from '../cellPresence'
import { DatabaseContext } from '../context'
import type { DatabaseContextValue } from '../context'
import { showInPlace } from '../live'
import { viewConfig } from '../model/types'
import type { Database, Property, QueryResult, Row, RowDetail, View } from '../model/types'
import { clearOffer, offerUndo, takeOffer } from '../undoOffer'
import { useDatabaseActions } from '../useDatabaseActions'
import { ViewControlsContext } from '../viewContext'
import type { ViewControls } from '../viewContext'
import { TableView } from './TableView'

vi.mock('@/features/pages/page/upload', () => ({ uploadAttachment: vi.fn() }))
const { post, get } = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }))
vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  return { ...actual, api: { ...actual.api, POST: post, GET: get } }
})

const date = '2026-11-21T10:00:00Z'
const spec = {
  filter: null,
  sorts: [{ property: 'points', direction: 'ascending' as const }],
  group_by: null,
  search: '',
}
const properties: Property[] = [
  { id: 'title', name: 'Name', type: 'title', config: {}, deleted_at: null },
  { id: 'points', name: 'Points', type: 'number', config: {}, deleted_at: null },
  { id: 'files', name: 'Files', type: 'files', config: {}, deleted_at: null },
]

function row(id: string, points: number): Row {
  return {
    id,
    project_id: 'project',
    database_id: 'db',
    title: id,
    number: null,
    level_rank: 10,
    version: 1,
    icon: null,
    position: 1,
    created_at: date,
    created_by_id: null,
    updated_at: date,
    updated_by_id: null,
    updated_by_agent: null,
    created_by_agent: null,
    trashed_at: null,
    public_form_submission: false,
    cover: null,
    automation_suggestions: {},
    colors: null,
    values: { points },
  }
}

const emptyResult: Schemas['SpreadsheetResult'] = { updated: [], created: [], skipped: [] }

function rowPage(rows: Row[]): QueryResult {
  return {
    rows,
    users: [],
    total: rows.length,
    next_cursor: null,
    groups: null,
    chart: null,
    filter_revision: null,
  }
}

function setup(
  initial: Row[],
  extraProperties: Property[] = [],
  rowLimit: 25 | null = 25,
  viewportHeight = 500,
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const writeCells = vi
    .fn<(body: Schemas['SpreadsheetWrite']) => Promise<Schemas['SpreadsheetResult']>>()
    .mockResolvedValue(emptyResult)
  let serverRows = initial
  const readRows = vi.fn<() => Promise<QueryResult>>(async () => rowPage(serverRows))
  post.mockImplementation(
    async (path: string, { body }: { body: Schemas['SpreadsheetWrite'] }) => ({
      data: path.endsWith('/spreadsheet') ? await writeCells(body) : await readRows(),
      response: { ok: true },
    }),
  )
  get.mockImplementation(
    async (_path: string, options: { params: { path: { row_id: string } } }) => ({
      data: serverRows.find(({ id }) => id === options.params.path.row_id),
      response: { ok: true },
    }),
  )
  const refresh = (rows: Row[]) => {
    serverRows = rows
    client.setQueryData<InfiniteData<QueryResult>>(
      databaseKeys.query('db', spec, undefined, rowLimit ?? 100),
      {
        pages: [rowPage(rows)],
        pageParams: [null],
      },
    )
  }
  refresh(initial)
  const view: View = {
    id: 'view',
    name: 'Sorted table',
    database_id: 'db',
    layout: 'table',
    position: 1,
    filter_revision: 0,
    has_missing_properties: false,
    page_id: null,
    config: { row_limit: rowLimit },
    created_at: date,
    updated_at: date,
  }
  const config = viewConfig(view)
  const visible = [...properties, ...extraProperties]
  const database = { id: 'db', properties: visible } as Database
  const context = {
    database,
    workspace: { id: 'ws', kind: 'team' },
    project: { id: 'project' },
    canEdit: true,
    propertyById: (id: string) => visible.find((property) => property.id === id),
    cells: { locale: 'en', userName: () => undefined, userIdByName: () => undefined },
    me: { id: 'editor', name: 'Editor' },
    learnUsers: () => {},
  } as unknown as DatabaseContextValue
  const controls = { view, spec, config, saved: config, visible } as ViewControls
  const scroller = document.createElement('div')
  Object.defineProperties(scroller, {
    clientHeight: { value: viewportHeight },
    clientWidth: { value: 1000 },
    scrollHeight: { value: initial.length * 36 + viewportHeight },
    scrollTo: { value: () => {} },
  })
  let show: (shown: Property[]) => void = () => {}
  function Subject() {
    const actions = useDatabaseActions(database)
    const [shown, setShown] = useState(visible)
    show = setShown
    return (
      <DatabaseContext.Provider
        value={{
          ...context,
          actions: {
            ...actions,
            replayHistory: async () => {
              takeOffer('db')
            },
          },
        }}
      >
        <ViewControlsContext.Provider value={{ ...controls, visible: shown }}>
          <TableView scroller={scroller} />
        </ViewControlsContext.Provider>
      </DatabaseContext.Provider>
    )
  }
  render(
    <QueryClientProvider client={client}>
      <Toaster>
        <Subject />
      </Toaster>
    </QueryClientProvider>,
  )
  return {
    client,
    refresh,
    writeCells,
    readRows,
    scroller,
    show: (shown: Property[]) => show(shown),
  }
}

function cell(index: number, col: number) {
  return screen
    .getByRole('grid')
    .querySelector<HTMLElement>(`[data-cell][data-row="${index}"][data-col="${col}"]`)!
}

function edit(index: number, col: number) {
  const target = cell(index, col)
  fireEvent.mouseDown(target)
  fireEvent.click(target)
  return within(target)
}

function enterText(editor: HTMLElement, value: string) {
  fireEvent.change(editor, { target: { value } })
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
  vi.mocked(uploadAttachment).mockReset()
})

afterEach(clearOffer)

it('mounts only the visible rows of a 2,000-row table with All', () => {
  const rows = Array.from({ length: 2_000 }, (_, index) => row(`Row ${index + 1}`, index))
  const { readRows, scroller } = setup(rows, [], null)
  const grid = screen.getByRole('grid')
  expect(grid).toHaveAttribute('aria-rowcount', '2001')
  expect(grid.querySelectorAll('[data-database-row-id]').length).toBeLessThan(40)
  expect(screen.getByText('Row 1')).toBeVisible()
  expect(screen.queryByText('Row 2000')).toBeNull()

  fireEvent.scroll(scroller, { target: { scrollTop: 36_000 } })
  expect(screen.getByText('Row 1001')).toBeVisible()
  expect(screen.queryByText('Row 1')).toBeNull()
  expect(grid.querySelectorAll('[data-database-row-id]').length).toBeLessThan(40)
  expect(readRows).not.toHaveBeenCalled()
})

it('keeps the mounted table rows bounded through repeated Show more actions', () => {
  const rows = Array.from({ length: 250 }, (_, index) => row(`Row ${index + 1}`, index))
  const { scroller, readRows } = setup(rows)
  const grid = screen.getByRole('grid')
  for (let shown = 25; shown < 150; shown += 25) {
    fireEvent.click(screen.getByRole('button', { name: `Show more (${250 - shown} remaining)` }))
    fireEvent.scroll(scroller, { target: { scrollTop: shown * 36 } })
    expect(screen.getByText(`Row ${shown + 1}`)).toBeVisible()
    expect(grid.querySelectorAll('[data-database-row-id]').length).toBeLessThan(40)
  }
  expect(readRows).not.toHaveBeenCalled()
})

it('extends the visible window when paste writes into cached rows beyond the limit', async () => {
  const rows = Array.from({ length: 30 }, (_, index) => row(`Row ${index + 1}`, index))
  const { writeCells } = setup(rows, [], 25, 1_200)
  const lastVisible = cell(24, 1)
  expect(cell(25, 1)).toBeNull()
  fireEvent.mouseDown(lastVisible)
  fireEvent.paste(screen.getByRole('grid'), {
    clipboardData: { getData: (type: string) => (type === 'text/plain' ? '40\n41\n42' : '') },
  })

  await waitFor(() => expect(writeCells).toHaveBeenCalledOnce())
  expect(writeCells.mock.calls[0]?.[0].cells.map(({ row_id }) => row_id)).toEqual([
    'Row 25',
    'Row 26',
    'Row 27',
  ])
  expect(await screen.findByText('Row 27')).toBeVisible()
  expect(screen.queryByRole('button', { name: /Show more/ })).toBeNull()
})

it('reserves undo for the text field until focus returns to the grid', async () => {
  const { writeCells } = setup([row('First', 1)])
  const restore = vi.fn()
  const dismiss = vi.fn()
  offerUndo('db', restore, dismiss)

  const draft = edit(0, 0).getByRole('textbox')
  enterText(draft, 'Draft title')
  expect(fireEvent.keyDown(draft, { key: 'z', ctrlKey: true })).toBe(true)
  expect(restore).not.toHaveBeenCalled()
  fireEvent.keyDown(draft, { key: 'Escape' })

  const untouched = edit(0, 0).getByRole('textbox')
  expect(fireEvent.keyDown(untouched, { key: 'z', metaKey: true })).toBe(true)
  expect(restore).not.toHaveBeenCalled()
  fireEvent.keyDown(untouched, { key: 'Escape' })
  expect(fireEvent.keyDown(screen.getByRole('grid'), { key: 'z', metaKey: true })).toBe(false)
  await waitFor(() => expect(restore).toHaveBeenCalledOnce())
  expect(dismiss).toHaveBeenCalledOnce()
  expect(writeCells).not.toHaveBeenCalled()
  expect(screen.getByRole('grid')).toHaveFocus()
})

describe('table edits during a refresh or another write', () => {
  it.each([
    {
      type: 'select',
      value: 'choice',
      config: { options: [{ id: 'choice', name: 'Picked', color: 'blue' }] },
    },
    {
      type: 'relation',
      value: [{ id: 'choice', title: 'Picked', icon: null }],
      config: { database_id: 'target' },
    },
  ] as const)(
    'immediately shows a $type selection and retains it while the view refetches',
    async ({ type, value, config }) => {
      const first = row('First', 1)
      const { client, writeCells, readRows } = setup(
        [first],
        [{ id: 'choice', name: 'Choice', type, config, deleted_at: null }],
      )
      client.setQueryData(
        databaseKeys.picker('target', ''),
        rowPage([{ ...row('choice', 0), title: 'Picked' }]),
      )
      const write = deferred<Schemas['SpreadsheetResult']>()
      const reread = deferred<QueryResult>()
      writeCells.mockReturnValueOnce(write.promise)
      readRows.mockReturnValueOnce(reread.promise)
      edit(0, 3)
      const option = await screen.findByRole('option', { name: 'Picked' })
      fireEvent.click(option)
      if (type === 'relation') {
        const linked = await screen.findByRole('group', { name: /linked/i })
        expect(within(linked).getByRole('option', { name: 'Picked' })).toBeVisible()
        fireEvent.keyDown(screen.getByRole('combobox', { name: 'Choice' }), { key: 'Escape' })
      }
      expect(await within(cell(0, 3)).findByText('Picked')).toBeVisible()
      expect(writeCells.mock.calls[0]?.[0].cells[0]?.value).toEqual(
        type === 'relation' ? ['choice'] : 'choice',
      )
      await act(async () => {
        void client.invalidateQueries({ queryKey: databaseKeys.rows('db') })
      })
      expect(readRows).not.toHaveBeenCalled()

      const confirmed: RowDetail = {
        ...first,
        version: 2,
        values: { ...first.values, choice: value },
        role: 'editor',
        users: [],
        history_revision: 'after',
        moves: null,
        has_changes: false,
      }
      await act(async () =>
        write.resolve({
          ...emptyResult,
          updated: [
            {
              row: confirmed,
              previous: first,
              previous_values: { choice: null },
              previous_history_revision: 'before',
              previous_placement: null,
            },
          ],
        }),
      )
      await waitFor(() => expect(readRows).toHaveBeenCalledOnce())
      expect(within(cell(0, 3)).getByText('Picked')).toBeVisible()
      expect(client.getQueryData(databaseKeys.row(first.id))).toEqual(confirmed)
      await act(async () => reread.resolve(rowPage([confirmed])))
    },
  )

  it('keeps the draft and cursor on the same cell as a sorted query moves its row', async () => {
    const first = row('First', 1)
    const second = row('Second', 2)
    const { refresh, writeCells } = setup([first, second])
    enterText(edit(0, 1).getByRole('textbox', { name: 'Points' }), '10')

    act(() => refresh([{ ...second, version: 2, values: { points: 0 } }, first]))
    await waitFor(() => expect(cell(1, 1)).toHaveAttribute('aria-selected', 'true'))
    const draft = within(cell(1, 1)).getByRole('textbox', { name: 'Points' })
    expect(draft).toHaveValue('10')
    expect(draft).toHaveFocus()
    expect(writeCells).not.toHaveBeenCalled()
    fireEvent.keyDown(draft, { key: 'Tab' })
    await waitFor(() =>
      expect(writeCells).toHaveBeenCalledWith(
        expect.objectContaining({
          cells: [expect.objectContaining({ row_id: first.id, property_id: 'points', value: 10 })],
        }),
      ),
    )
    expect(cell(1, 2)).toHaveAttribute('aria-selected', 'true')
  })

  it('keeps the cursor on its row when others add one above', async () => {
    const first = row('First', 1)
    const second = row('Second', 2)
    const { refresh } = setup([first, second])
    fireEvent.mouseDown(cell(1, 1))
    expect(cell(1, 1)).toHaveAttribute('aria-selected', 'true')

    act(() => refresh([row('Zero', 0), first, second]))
    await waitFor(() => expect(cell(2, 1)).toHaveAttribute('aria-selected', 'true'))
    expect(cell(1, 1)).not.toHaveAttribute('aria-selected')
  })

  it('keeps a range only while it is of the same rows', async () => {
    const [a, b, c, d] = ['A', 'B', 'C', 'D'].map(row) as [Row, Row, Row, Row]
    const { refresh } = setup([a, b, c, d])
    const selected = () =>
      [0, 1, 2, 3, 4, 5].filter((index) => cell(index, 1)?.getAttribute('aria-selected') === 'true')
    // From the last row up to the first, where the cursor is.
    fireEvent.mouseDown(cell(3, 1))
    fireEvent.mouseDown(cell(0, 1), { shiftKey: true })
    expect(selected()).toEqual([0, 1, 2, 3])

    // All of them further down, and those between the two ends in another order.
    act(() => refresh([row('Zero', 0), a, c, b, d]))
    await waitFor(() => expect(cell(2, 1)).toHaveTextContent('2'))
    expect(selected()).toEqual([1, 2, 3, 4])

    // A row of someone else in between: only the cell with the cursor is left.
    act(() => refresh([row('Zero', 0), a, row('New', 0), c, b, d]))
    await waitFor(() => expect(selected()).toEqual([1]))
  })

  it('lets go of a range when another row takes a place inside it', async () => {
    const [a, b, c, d] = ['A', 'B', 'C', 'D'].map(row) as [Row, Row, Row, Row]
    const { refresh } = setup([a, b, c, d])
    fireEvent.mouseDown(cell(2, 1))
    fireEvent.mouseDown(cell(0, 1), { shiftKey: true })

    // Both ends stay where they are.
    act(() => refresh([a, d, c, b]))
    await waitFor(() => expect(cell(1, 1)).not.toHaveAttribute('aria-selected'))
    expect(cell(0, 1)).toHaveAttribute('aria-selected', 'true')
  })

  it('keeps the cursor inside the table when its row and the columns change together', async () => {
    const first = row('First', 1)
    const extra = { ...properties[1]!, id: 'more', name: 'More' }
    const { refresh, show } = setup([first], [extra])
    fireEvent.mouseDown(cell(0, 3))
    act(() => {
      show(properties)
      refresh([row('Zero', 0), first])
    })
    await waitFor(() => expect(cell(1, 2)).toHaveAttribute('aria-selected', 'true'))
  })

  it('shows what others write while a cell is being written, and moves nothing', async () => {
    const first = row('First', 1)
    const second = row('Second', 2)
    const { client } = setup([first, second])
    const field = edit(0, 1).getByRole('textbox', { name: 'Points' })
    enterText(field, '10')

    get.mockImplementation((_path: string, { params }: { params: { path: { row_id: string } } }) =>
      Promise.resolve({
        data: {
          ...(params.path.row_id === first.id ? first : second),
          version: 2,
          values: { points: params.path.row_id === first.id ? 50 : 0 },
        },
        response: new Response(),
      }),
    )
    await act(() =>
      showInPlace(
        client,
        'db',
        new Set([first.id, second.id, 'never seen']),
        new AbortController().signal,
      ),
    )

    // The sort would put it first: it stays where it was, with its new value.
    await waitFor(() => expect(cell(1, 1)).toHaveTextContent('0'))
    expect(field).toHaveValue('10')
    expect(field).toHaveFocus()
  })

  it('names who is on a cell, on that cell only', () => {
    const first = row('First', 1)
    setup([first, row('Second', 2)])
    const event = { database_id: 'db', row_id: first.id, user_id: 'anna', name: 'Anna Neri' }
    act(() => placePerson({ ...event, property_id: 'points' }))
    expect(cell(0, 1)).toHaveTextContent('Anna Neri')
    expect(cell(0, 1)).toHaveAttribute('aria-description', 'Here now: Anna Neri')
    expect(screen.getAllByText('Anna Neri')).toHaveLength(1)
    act(() => placePerson({ ...event, property_id: null }))
    expect(screen.queryByText('Anna Neri')).toBeNull()
  })

  it('shows a conflict if the edited row drops out of the query', async () => {
    const first = row('First', 1)
    const second = row('Second', 2)
    const { refresh, writeCells } = setup([first, second])
    enterText(edit(0, 1).getByRole('textbox'), '10')
    act(() => refresh([second]))
    expect(
      await screen.findByText(/The row changed or the cell can no longer be edited/),
    ).toBeVisible()
    expect(screen.queryByRole('textbox', { name: 'Points' })).toBeNull()
    expect(writeCells).not.toHaveBeenCalled()
  })

  it('waits for an inline save and advances the next paste version while retaining its cell value', async () => {
    const first = row('First', 1)
    const { writeCells } = setup([first])
    const saving = deferred<Schemas['SpreadsheetResult']>()
    writeCells.mockReturnValueOnce(saving.promise)
    const title = edit(0, 0).getByRole('textbox')
    enterText(title, 'Renamed')
    fireEvent.keyDown(title, { key: 'Tab' })
    await waitFor(() => expect(writeCells).toHaveBeenCalledTimes(1))
    fireEvent.paste(screen.getByRole('grid'), {
      clipboardData: { getData: (type: string) => (type === 'text/plain' ? '42' : '') },
    })
    expect(writeCells).toHaveBeenCalledTimes(1)

    saving.resolve({
      ...emptyResult,
      updated: [
        {
          row: {
            ...first,
            title: 'Renamed',
            version: 2,
            role: 'editor',
            users: [],
            history_revision: 'after',
            moves: null,
            has_changes: false,
          },
          previous: first,
          previous_history_revision: 'before',
          previous_values: { title: first.title },
          previous_placement: null,
        },
      ],
    })
    await waitFor(() =>
      expect(writeCells).toHaveBeenNthCalledWith(
        2,
        expect.objectContaining({
          cells: [
            expect.objectContaining({
              row_id: first.id,
              property_id: 'points',
              expected_version: 2,
              expected_value: 1,
              value: 42,
            }),
          ],
        }),
      ),
    )
  })

  it.each([false, true])(
    'attaches after the Files picker closes and reports conflicts (%s)',
    async (conflict) => {
      const first = row('First', 1)
      const { writeCells } = setup([first, row('Second', 2)])
      if (conflict) writeCells.mockResolvedValueOnce({ ...emptyResult, skipped: [0] })
      const uploaded = deferred<string>()
      vi.mocked(uploadAttachment).mockReturnValueOnce(uploaded.promise)
      edit(0, 2)
      const picker = screen.getByRole('group', { name: 'Files' })
      fireEvent.change(picker.querySelector('input[type="file"]')!, {
        target: { files: [new File(['text'], 'draft?.txt', { type: 'text/plain' })] },
      })
      expect(uploadAttachment).toHaveBeenCalledTimes(1)
      fireEvent.keyDown(picker, { key: 'Escape' })
      expect(screen.queryByRole('group', { name: 'Files' })).toBeNull()

      const otherEditor = edit(1, 1).getByRole('textbox')
      uploaded.resolve('/api/v1/attachments/attachment-id/content')
      await waitFor(() =>
        expect(writeCells).toHaveBeenCalledWith(
          expect.objectContaining({
            cells: [
              expect.objectContaining({
                row_id: first.id,
                property_id: 'files',
                expected_version: 1,
                expected_value: null,
                value: ['attachment-id'],
              }),
            ],
          }),
        ),
      )
      if (conflict) {
        expect(
          await screen.findByText(/The row changed or the cell can no longer be edited/),
        ).toBeVisible()
      }
      expect(otherEditor).toHaveFocus()
    },
  )
})
