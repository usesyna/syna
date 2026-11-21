import { OpenRowContext, RevealRowContext, useReportRows } from '../row/navigation'
import { useVirtualizer } from '@tanstack/react-virtual'
import {
  ChevronDown,
  ChevronRight,
  GripVertical,
  Maximize2,
  PanelRight,
  Plus,
  WrapText,
} from 'lucide-react'
import { ContextMenu as ContextMenuPrimitive } from 'radix-ui'
import {
  memo,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import type {
  ClipboardEvent,
  CSSProperties,
  DragEvent,
  KeyboardEvent,
  MouseEvent,
  PointerEvent,
} from 'react'
import { useTranslation } from 'react-i18next'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  DropdownMenu,
  DropdownMenuTrigger,
  menuItemClasses,
  menuSeparatorClasses,
  menuSurfaceClasses,
} from '@/components/ui/DropdownMenu'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { flattenRows, useCalculations, useRows } from '../api'
import { CellDisplay } from '../components/CellDisplay'
import { SubpagesCell } from '../components/SubpagesCell'
import { CellEditor } from '../components/CellEditor'
import type { Direction } from '../components/CellEditor'
import { writeValueOf } from '../components/editors'
import { GroupLabel } from '../components/GroupLabel'
import { TypeIcon } from '../components/look'
import { useAnnounce } from '../components/Announcer'
import { useDatabaseContext } from '../context'
import { valuesForFilter, quickFilter } from '../model/filters'
import { keyAction, parseTsv, pasteTargets, toTsv } from '../model/grid'
import type { CellPos } from '../model/grid'
import { groupResults, usableCalculations } from '../model/calculations'
import type { CalculationResult } from '../model/calculations'
import { columnWrapLimit, isEditable } from '../model/types'
import type { GroupKey, Property, PropertyType, Row, WrapLimit } from '../model/types'
import { cellText, cellValue, parseCellText } from '../model/values'
import { moveVisible, orderGroups } from '../model/viewState'
import { AddProperty } from '../properties/AddProperty'
import type { PropertySetup } from '../properties/AddProperty'
import { ConvertDialog } from '../properties/ConvertDialog'
import { PropertyDialog } from '../properties/PropertyDialog'
import { PropertyMenu } from '../properties/PropertyMenu'
import { useViewControls } from '../viewContext'
import { useCellDrag } from './cellDrag'
import { offerTime, takeOffer } from '../undoOffer'
import { GridStore, parseSlice, useRowSlice } from './gridStore'
import { planRedo, remember } from './history'
import type { HistoryEntry, HistoryStep } from './history'
import { CalculationsRow } from './CalculationsRow'
import { SelectionBar } from './SelectionBar'
import { usePlaceInView } from '../properties/AddProperty'

export const GUTTER = 36
export const ROW_HEIGHT = 36
const ADD_COLUMN = 44
const PAGE_SIZE = 100
const GROUP_PAGE = 50

const DEFAULT_WIDTHS: Partial<Record<PropertyType, number>> = {
  title: 280,
  text: 240,
  number: 120,
  checkbox: 100,
  date: 180,
  select: 160,
  status: 150,
  multi_select: 220,
  person: 180,
  url: 200,
  email: 210,
  phone: 150,
  files: 200,
  relation: 220,
  sub_pages: 280,
  rollup: 150,
  formula: 170,
  created_time: 180,
  last_edited_time: 180,
  created_by: 170,
  last_edited_by: 170,
  unique_id: 100,
}

interface Column {
  prop: Property
  width: number
  left: number
  wraps: boolean
  lineLimit: WrapLimit | undefined
}

/** What the rows ask of the table, kept stable so that rows only re-render when they change. */
interface TableApi {
  store: GridStore
  columns: Column[]
  template: string
  canEdit: boolean
  variableHeight: boolean
  onCellDown: (event: MouseEvent, row: number, col: number) => void
  onCellEnter: (event: MouseEvent, row: number, col: number) => void
  onCellDouble: (row: number, col: number) => void
  commit: (
    row: number,
    col: number,
    display: unknown,
    options?: { close?: boolean; move?: Direction },
  ) => void
  closeEditor: (move?: Direction) => void
  focusGrid: () => void
  open: (row: Row, mode?: 'peek' | 'page') => void
  toggleSelect: (row: Row, index: number, shift: boolean) => void
  toggleCheckbox: (row: number, col: number) => void
}

function widthOf(prop: Property, widths: Record<string, number>): number {
  return widths[prop.id] ?? DEFAULT_WIDTHS[prop.type] ?? 180
}

/** The table layout: a spreadsheet of the rows, edited in place, read from the keyboard. */
export function TableView({ scroller }: { scroller: HTMLElement | null }) {
  const { t } = useTranslation('databases')
  const context = useDatabaseContext()
  const { database, canEdit, actions, cells, me } = context
  const controls = useViewControls()
  const { config, visible, spec, saved } = controls
  const announce = useAnnounce()
  const grouped = Boolean(spec.group_by)
  const groupProp = grouped
    ? database.properties.find((prop) => prop.id === spec.group_by)
    : undefined

  // --- Data ------------------------------------------------------------------

  const flat = useRows(database.id, spec, { pageSize: PAGE_SIZE, enabled: !grouped })
  const groupsQuery = useRows(database.id, spec, { pageSize: 1, enabled: grouped })
  const loading = grouped ? groupsQuery.isPending : flat.isPending
  const flatRows = useMemo(() => flattenRows(flat.data), [flat.data])
  const total = grouped
    ? (groupsQuery.data?.pages[0]?.total ?? 0)
    : (flat.data?.pages[0]?.total ?? 0)
  useEffect(() => {
    const users = flat.data?.pages.flatMap((page) => page.users) ?? []
    if (users.length) context.learnUsers(users)
  }, [flat.data, context])
  // The numbers under the columns: one request for the table and all its groups.
  const calculations = useMemo(
    () => usableCalculations(config.calculations, visible),
    [config.calculations, visible],
  )
  const calc = useCalculations(database.id, spec, calculations)

  const groups = useMemo(
    () =>
      orderGroups(groupsQuery.data?.pages[0]?.groups ?? [], config).filter(
        (group) => !group.hidden,
      ),
    [groupsQuery.data, config],
  )
  const [collapsed, setCollapsed] = useState<Set<GroupKey>>(() => new Set())
  const [sectionRows, setSectionRows] = useState<Map<GroupKey, Row[]>>(() => new Map())
  const reportSection = useCallback((key: GroupKey, rows: Row[]) => {
    setSectionRows((current) => {
      const before = current.get(key)
      if (
        before &&
        before.length === rows.length &&
        before.every((row, index) => row === rows[index])
      ) {
        return current
      }
      return new Map(current).set(key, rows)
    })
  }, [])

  const sections = useMemo(() => {
    let start = 0
    return groups.map((group) => {
      const rows = collapsed.has(group.key) ? [] : (sectionRows.get(group.key) ?? [])
      const section = { group, start, rows }
      start += rows.length
      return section
    })
  }, [groups, collapsed, sectionRows])
  const rows = useMemo(
    () => (grouped ? sections.flatMap((section) => section.rows) : flatRows),
    [grouped, sections, flatRows],
  )
  useReportRows(
    rows,
    0,
    grouped
      ? !groupsQuery.isPlaceholderData && !groupsQuery.isError
      : !flat.isPlaceholderData && !flat.isError,
  )
  const revealRow = useContext(RevealRowContext)
  const revealIndex = revealRow ? rows.findIndex((row) => row.id === revealRow.id) : -1
  const rowsRef = useRef(rows)
  rowsRef.current = rows

  // --- Columns ---------------------------------------------------------------

  const [liveWidths, setLiveWidths] = useState<Record<string, number>>({})
  const columns = useMemo(() => {
    const widths = { ...config.property_widths, ...liveWidths }
    let left = GUTTER
    return visible.map((prop) => {
      const lineLimit = columnWrapLimit(config, prop)
      const wraps = lineLimit === undefined ? config.wrap_cells : lineLimit !== 1
      const column = { prop, width: widthOf(prop, widths), left, wraps, lineLimit }
      left += column.width
      return column
    })
  }, [visible, config, liveWidths])
  const wrappedColumns = columns.filter((column) => column.wraps)
  const variableHeight = wrappedColumns.length > 0
  const columnsRef = useRef(columns)
  columnsRef.current = columns
  const contentWidth =
    GUTTER + columns.reduce((sum, column) => sum + column.width, 0) + (canEdit ? ADD_COLUMN : 0)
  const template = `${GUTTER}px ${columns.map((column) => `${column.width}px`).join(' ')}${canEdit ? ` ${ADD_COLUMN}px` : ''} minmax(0, 1fr)`

  // --- Grid state ------------------------------------------------------------

  const store = useMemo(() => new GridStore(), [])
  const drag = useCellDrag(store)
  const gridRef = useRef<HTMLDivElement>(null)
  const bodyRef = useRef<HTMLDivElement>(null)
  const [selected, setSelected] = useState<Set<string>>(() => new Set())
  const lastSelected = useRef<number | null>(null)
  const undoStack = useRef<HistoryStep[]>([])
  const redoStack = useRef<HistoryStep[]>([])
  const [menuCell, setMenuCell] = useState<CellPos | null>(null)

  // Rows and columns that went away take the cursor with them.
  useEffect(() => {
    const { cursor, editing } = store.get()
    if (!cursor) return
    if (cursor.row >= rows.length || cursor.col >= columns.length) {
      store.set({
        cursor: rows.length
          ? {
              row: Math.min(cursor.row, rows.length - 1),
              col: Math.min(cursor.col, columns.length - 1),
            }
          : null,
        anchor: null,
        editing: editing && editing.row < rows.length ? editing : null,
      })
    }
  }, [rows.length, columns.length, store])

  // --- Virtual rows (flat) ---------------------------------------------------

  const [scrollMargin, setScrollMargin] = useState(0)
  useLayoutEffect(() => {
    const body = bodyRef.current
    if (!scroller || !body) return
    const measure = () => {
      const offset =
        body.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop
      setScrollMargin((current) => (Math.abs(current - offset) > 0.5 ? offset : current))
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(scroller.firstElementChild ?? scroller)
    return () => observer.disconnect()
  }, [scroller, grouped, loading])

  const rowCount = grouped ? 0 : Math.max(total, flatRows.length)
  const getItemKey = useCallback((index: number) => flatRows[index]?.id ?? index, [flatRows])
  // eslint-disable-next-line react-hooks/incompatible-library -- rows re-render on scroll anyway
  const virtualizer = useVirtualizer<HTMLElement, HTMLDivElement>({
    count: rowCount,
    getScrollElement: () => scroller,
    getItemKey,
    estimateSize: () => ROW_HEIGHT,
    overscan: 10,
    scrollMargin,
    enabled: !grouped,
  })
  // Mounted rows resize automatically. When a saved column layout changes, discard heights
  // from offscreen rows and immediately remeasure the mounted ones in the new layout.
  const rowLayout = wrappedColumns
    .map(({ prop, lineLimit }) => `${prop.id}:${widthOf(prop, saved.property_widths)}:${lineLimit}`)
    .join(',')
  useLayoutEffect(() => {
    if (grouped) return
    virtualizer.measure()
    // Rebuild the estimates before replacing them with the current DOM heights.
    virtualizer.getTotalSize()
    bodyRef.current
      ?.querySelectorAll<HTMLDivElement>('[data-index]')
      .forEach((row) => virtualizer.resizeItem(Number(row.dataset.index), row.offsetHeight))
  }, [virtualizer, grouped, rowLayout, controls.view.id])

  useLayoutEffect(() => {
    if (!grouped && scroller && revealIndex >= 0) {
      virtualizer.scrollToIndex(revealIndex, { align: 'auto' })
    }
  }, [grouped, scroller, revealIndex, virtualizer])

  const items = virtualizer.getVirtualItems()
  const lastIndex = items.at(-1)?.index ?? 0
  useEffect(() => {
    if (grouped) return
    if (lastIndex >= flatRows.length - 30 && flat.hasNextPage && !flat.isFetchingNextPage) {
      void flat.fetchNextPage()
    }
  }, [grouped, lastIndex, flatRows.length, flat])

  useEffect(() => {
    if (
      !grouped &&
      revealRow?.seek &&
      revealIndex < 0 &&
      flat.hasNextPage &&
      !flat.isFetching &&
      !flat.isError &&
      !flat.isPlaceholderData
    ) {
      void flat.fetchNextPage()
    }
  }, [grouped, revealRow, revealIndex, flat])

  // --- Helpers ---------------------------------------------------------------

  const focusGrid = useCallback(() => {
    gridRef.current?.focus({ preventScroll: true })
  }, [])

  const scrollToCell = useCallback(
    (pos: CellPos) => {
      if (!grouped) virtualizer.scrollToIndex(pos.row, { align: 'auto' })
      else {
        document
          .getElementById(cellId(database.id, pos.row, pos.col))
          ?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
      }
      const column = columnsRef.current[pos.col]
      if (!scroller || !column || pos.col === 0) return
      const pinned = GUTTER + (columnsRef.current[0]?.width ?? 0)
      const left = column.left
      const right = left + column.width
      if (left - scroller.scrollLeft < pinned) scroller.scrollLeft = left - pinned
      else if (right - scroller.scrollLeft > scroller.clientWidth)
        scroller.scrollLeft = right - scroller.clientWidth
    },
    [grouped, virtualizer, scroller, database.id],
  )

  const moveTo = useCallback(
    (to: CellPos, extend = false) => {
      const { cursor, anchor } = store.get()
      store.set({ cursor: to, anchor: extend ? (anchor ?? cursor ?? to) : null, editing: null })
      scrollToCell(to)
    },
    [store, scrollToCell],
  )

  const step = useCallback(
    (move: Direction | undefined) => {
      const { cursor } = store.get()
      if (!cursor || !move) return
      const delta = { up: [-1, 0], down: [1, 0], left: [0, -1], right: [0, 1] }[move]
      const row = Math.max(0, Math.min(rowsRef.current.length - 1, cursor.row + delta[0]!))
      const col = Math.max(0, Math.min(columnsRef.current.length - 1, cursor.col + delta[1]!))
      moveTo({ row, col })
    },
    [store, moveTo],
  )

  const write = useCallback(
    (
      changes: { row: Row; prop: Property; display: unknown }[],
      record = true,
      keepRedo = false,
    ) => {
      const byRow = new Map<
        string,
        {
          row: Row
          write: Record<string, unknown>
          display: Record<string, unknown>
          title?: string
        }
      >()
      const entries: HistoryEntry[] = []
      for (const { row, prop, display } of changes) {
        if (!isEditable(prop)) continue
        const entry = byRow.get(row.id) ?? { row, write: {}, display: {} }
        if (prop.type === 'title') entry.title = typeof display === 'string' ? display : ''
        else {
          entry.write[prop.id] = writeValueOf(prop, display)
          entry.display[prop.id] = display
        }
        byRow.set(row.id, entry)
        entries.push({ row, prop, before: cellValue(row, prop), after: display })
      }
      for (const entry of byRow.values()) {
        const hasValues = Object.keys(entry.write).length > 0
        void actions.updateRow(
          entry.row,
          {
            ...(hasValues ? { values: entry.write } : {}),
            ...(entry.title !== undefined ? { title: entry.title } : {}),
          },
          {
            ...(hasValues ? { values: entry.display } : {}),
            ...(entry.title !== undefined ? { title: entry.title } : {}),
          },
        )
      }
      if (record && entries.length) {
        remember(undoStack.current, { entries, at: Date.now() })
        // A new edit starts a new future.
        if (!keepRedo) redoStack.current = []
      }
    },
    [actions],
  )

  const commit = useCallback(
    (
      rowIndex: number,
      col: number,
      display: unknown,
      options: { close?: boolean; move?: Direction } = {},
    ) => {
      const row = rowsRef.current[rowIndex]
      const column = columnsRef.current[col]
      if (!row || !column) return
      write([{ row, prop: column.prop, display }])
      if (options.close) {
        store.set({ editing: null })
        focusGrid()
        step(options.move)
      }
    },
    [write, store, focusGrid, step],
  )

  const closeEditor = useCallback(
    (move?: Direction) => {
      store.set({ editing: null })
      focusGrid()
      step(move)
    },
    [store, focusGrid, step],
  )

  const toggleCheckbox = useCallback(
    (rowIndex: number, col: number) => {
      const row = rowsRef.current[rowIndex]
      const column = columnsRef.current[col]
      if (!row || !column || column.prop.type !== 'checkbox' || !canEdit) return
      const next = row.values[column.prop.id] !== true
      write([{ row, prop: column.prop, display: next }])
      announce(t(next ? 'announce.checked' : 'announce.unchecked', { name: column.prop.name }))
    },
    [write, canEdit, announce, t],
  )

  const startEdit = useCallback(
    (pos: CellPos, initial?: string) => {
      const column = columnsRef.current[pos.col]
      if (!column || !canEdit || !isEditable(column.prop)) return
      store.set({ cursor: pos, anchor: null, editing: { ...pos, initial } })
    },
    [store, canEdit],
  )

  const open = context.openRow

  const toggleSelect = useCallback((row: Row, index: number, shift: boolean) => {
    setSelected((current) => {
      const next = new Set(current)
      if (shift && lastSelected.current !== null) {
        const [from, to] = [
          Math.min(lastSelected.current, index),
          Math.max(lastSelected.current, index),
        ]
        for (let i = from; i <= to; i += 1) {
          const item = rowsRef.current[i]
          if (item) next.add(item.id)
        }
      } else if (next.has(row.id)) next.delete(row.id)
      else next.add(row.id)
      lastSelected.current = index
      return next
    })
  }, [])

  const api = useMemo<TableApi>(
    () => ({
      store,
      columns,
      template,
      canEdit,
      variableHeight,
      onCellDown: (event, row, col) => {
        if (event.button !== 0) return
        // A press in a picker (a portal bubbles here too) or in the open editor is no selection.
        if (!event.currentTarget.contains(event.target as Node)) return
        const { editing } = store.get()
        if (editing?.row === row && editing.col === col) return
        const { cursor } = store.get()
        // No native text selection across cells while a range is picked.
        event.preventDefault()
        if (event.shiftKey && cursor) {
          store.set({ anchor: store.get().anchor ?? cursor, cursor: { row, col }, editing: null })
        } else {
          store.set({
            cursor: { row, col },
            anchor: null,
            editing:
              store.get().editing?.row === row && store.get().editing?.col === col
                ? store.get().editing
                : null,
          })
          drag.start()
        }
        focusGrid()
      },
      onCellEnter: (event, row, col) => drag.enter(event, row, col),
      onCellDouble: (row, col) => {
        const column = columns[col]
        if (column?.prop.type === 'checkbox') return
        startEdit({ row, col })
      },
      commit,
      closeEditor,
      focusGrid,
      open,
      toggleSelect,
      toggleCheckbox,
    }),
    [
      store,
      drag,
      columns,
      template,
      canEdit,
      variableHeight,
      focusGrid,
      startEdit,
      commit,
      closeEditor,
      open,
      toggleSelect,
      toggleCheckbox,
    ],
  )

  // --- New rows --------------------------------------------------------------

  const addRow = useCallback(
    async (extra: Record<string, unknown> = {}, focus = true) => {
      const values = { ...valuesForFilter(config.filter, database.properties, me.id), ...extra }
      const row = await actions.createRow({ title: '', values })
      if (!row || !focus) return
      // The row shows once the lists re-render: wait for it, a frame at a time.
      let frames = 0
      const focusNew = () => {
        const index = rowsRef.current.findIndex((item) => item.id === row.id)
        if (index === -1) {
          if ((frames += 1) < 120) requestAnimationFrame(focusNew)
          return
        }
        const pos = { row: index, col: 0 }
        scrollToCell(pos)
        startEdit(pos)
      }
      requestAnimationFrame(focusNew)
      announce(t('announce.rowAdded'))
    },
    [config.filter, database.properties, me.id, actions, scrollToCell, startEdit, announce, t],
  )

  // --- Keyboard and clipboard -----------------------------------------------

  function cellsInSelection(): { row: Row; prop: Property; index: number; col: number }[] {
    const { cursor } = store.get()
    const range =
      store.range() ??
      (cursor ? { top: cursor.row, bottom: cursor.row, left: cursor.col, right: cursor.col } : null)
    if (!range) return []
    const found = []
    for (let index = range.top; index <= range.bottom; index += 1) {
      const row = rowsRef.current[index]
      if (!row) continue
      for (let col = range.left; col <= range.right; col += 1) {
        const column = columnsRef.current[col]
        if (column) found.push({ row, prop: column.prop, index, col })
      }
    }
    return found
  }

  function clear() {
    const targets = cellsInSelection().filter((cell) => isEditable(cell.prop))
    write(
      targets.map(({ row, prop }) => ({
        row,
        prop,
        display:
          prop.type === 'title'
            ? ''
            : prop.type === 'checkbox'
              ? false
              : ['multi_select', 'person', 'relation', 'files'].includes(prop.type)
                ? []
                : null,
      })),
    )
    if (targets.length) announce(t('announce.cleared', { count: targets.length }))
  }

  function currentRow(row: Row): Row {
    return rowsRef.current.find((item) => item.id === row.id) ?? row
  }

  function undo() {
    const offered = offerTime(database.id)
    const last = undoStack.current.at(-1)
    // The latest action wins: a trash or a deletion with its toast still there, or the last edit.
    if (offered !== null && (!last || offered > last.at)) {
      takeOffer(database.id)
      return
    }
    const step = undoStack.current.pop()
    if (!step) return
    write(
      step.entries.map((entry) => ({
        row: currentRow(entry.row),
        prop: entry.prop,
        display: entry.before,
      })),
      false,
    )
    remember(redoStack.current, step)
    announce(t('announce.undone'))
  }

  function redo() {
    const step = redoStack.current.pop()
    if (!step) return
    const { apply, skipped } = planRedo(step, currentRow)
    if (apply.length) write(apply, true, true)
    if (skipped) announce(t('announce.redoSkipped', { count: skipped }))
    else announce(t('announce.redone'))
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.target !== event.currentTarget) return
    const state = store.get()
    if (state.editing) {
      // Keys typed before the editor took focus still belong to it.
      if (
        event.key.length === 1 &&
        !event.metaKey &&
        !event.ctrlKey &&
        state.editing.initial !== undefined
      ) {
        event.preventDefault()
        store.set({ editing: { ...state.editing, initial: state.editing.initial + event.key } })
      }
      return
    }
    const cursor = state.cursor
    if (!cursor) {
      if (
        ['ArrowDown', 'ArrowRight', 'Enter', 'Tab'].includes(event.key) &&
        rowsRef.current.length &&
        !event.shiftKey
      ) {
        event.preventDefault()
        moveTo({ row: 0, col: 0 })
      }
      return
    }
    const column = columnsRef.current[cursor.col]
    const action = keyAction(
      {
        key: event.key,
        shift: event.shiftKey,
        mod: event.metaKey || event.ctrlKey,
        alt: event.altKey,
      },
      cursor,
      { rows: rowsRef.current.length, cols: columnsRef.current.length },
      {
        page: Math.max(1, Math.floor((scroller?.clientHeight ?? 400) / ROW_HEIGHT) - 2),
        checkbox: column?.prop.type === 'checkbox',
        editable: canEdit && Boolean(column && isEditable(column.prop)),
      },
    )
    const row = rowsRef.current[cursor.row]
    switch (action.kind) {
      case 'move':
        event.preventDefault()
        moveTo(action.to, action.extend)
        break
      case 'edit':
        event.preventDefault()
        startEdit(cursor, action.initial)
        break
      case 'toggle':
        event.preventDefault()
        toggleCheckbox(cursor.row, cursor.col)
        break
      case 'clear':
        event.preventDefault()
        clear()
        break
      case 'open':
        event.preventDefault()
        if (row) open(row, 'peek')
        break
      case 'addRow':
        event.preventDefault()
        if (canEdit) void addRow()
        break
      case 'selectAll':
        event.preventDefault()
        store.set({
          anchor: { row: 0, col: 0 },
          cursor: { row: rowsRef.current.length - 1, col: columnsRef.current.length - 1 },
        })
        break
      case 'selectRow':
        event.preventDefault()
        if (row) toggleSelect(row, cursor.row, false)
        break
      case 'undo':
        event.preventDefault()
        undo()
        break
      case 'redo':
        event.preventDefault()
        redo()
        break
      case 'exit':
        if (state.anchor) {
          event.preventDefault()
          store.set({ anchor: null })
        } else if (selected.size) {
          event.preventDefault()
          setSelected(new Set())
        }
        break
      default:
        break
    }
  }

  function onCopy(event: ClipboardEvent<HTMLDivElement>) {
    if (store.get().editing || event.target !== event.currentTarget) return
    const targets = cellsInSelection()
    if (!targets.length) return
    event.preventDefault()
    const matrix: string[][] = []
    let current = -1
    for (const cell of targets) {
      if (cell.index !== current) {
        matrix.push([])
        current = cell.index
      }
      matrix.at(-1)!.push(cellText(cell.prop, cellValue(cell.row, cell.prop), cells))
    }
    event.clipboardData.setData('text/plain', toTsv(matrix))
    announce(t('announce.copied', { count: targets.length }))
  }

  async function onPaste(event: ClipboardEvent<HTMLDivElement>) {
    if (!canEdit || store.get().editing || event.target !== event.currentTarget) return
    const cursor = store.get().cursor
    if (!cursor) return
    event.preventDefault()
    const data = parseTsv(event.clipboardData.getData('text/plain'))
    const targets = pasteTargets(data, cursor, store.range(), {
      rows: rowsRef.current.length,
      cols: columnsRef.current.length,
    })
    const parsed: { row: Row; prop: Property; value: unknown; newOptions?: string[] }[] = []
    let readOnly = 0
    for (const target of targets) {
      const row = rowsRef.current[target.row]
      const prop = columnsRef.current[target.col]?.prop
      if (!row || !prop) continue
      if (!isEditable(prop)) {
        readOnly += 1
        continue
      }
      if (prop.type === 'relation' || prop.type === 'files') continue
      const result = parseCellText(prop, target.text, cells)
      if (result) parsed.push({ row, prop, ...result })
    }
    // Options typed in the pasted text that the property lacks are created first.
    const missing = new Map<string, Set<string>>()
    for (const item of parsed) {
      for (const name of item.newOptions ?? []) {
        missing.set(item.prop.id, (missing.get(item.prop.id) ?? new Set()).add(name))
      }
    }
    const ids = new Map<string, Map<string, string>>()
    const fresh = new Map<string, Property>()
    for (const [propId, names] of missing) {
      const prop = context.propertyById(propId)
      if (!prop) continue
      const outcome = await actions.addOptions(prop, [...names])
      if (outcome) {
        ids.set(propId, outcome.ids)
        fresh.set(propId, outcome.prop)
      }
    }
    const resolve = (item: (typeof parsed)[number]) => {
      if (!item.newOptions) return item.value
      const map = ids.get(item.prop.id)
      const lookup = (name: unknown) => map?.get(String(name).toLocaleLowerCase()) ?? name
      return Array.isArray(item.value) ? item.value.map(lookup) : lookup(item.value)
    }
    write(
      parsed.map((item) => ({
        row: item.row,
        prop: fresh.get(item.prop.id) ?? item.prop,
        display: resolve(item),
      })),
    )
    const pasted = t('announce.pasted', { count: parsed.length })
    announce(readOnly ? `${pasted}. ${t('announce.pasteReadOnly', { count: readOnly })}` : pasted)
  }

  // --- Column resize and reorder -------------------------------------------

  function startResize(event: PointerEvent, prop: Property) {
    event.preventDefault()
    event.stopPropagation()
    const startX = event.clientX
    const startWidth = columnsRef.current.find((column) => column.prop.id === prop.id)?.width ?? 180
    let width = startWidth
    const onMove = (move: globalThis.PointerEvent) => {
      width = Math.max(80, Math.min(1000, Math.round(startWidth + move.clientX - startX)))
      setLiveWidths((current) => ({ ...current, [prop.id]: width }))
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      document.body.style.cursor = ''
      if (width !== startWidth && canEdit) {
        controls.saveConfig({ property_widths: { ...saved.property_widths, [prop.id]: width } })
      }
      setLiveWidths((current) => {
        const next = { ...current }
        delete next[prop.id]
        return canEdit ? { ...next, [prop.id]: width } : next
      })
    }
    document.body.style.cursor = 'col-resize'
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  const [openColumnMenu, setOpenColumnMenu] = useState<string | null>(null)
  const [dragColumn, setDragColumn] = useState<string | null>(null)
  const [dropBefore, setDropBefore] = useState<string | null | undefined>(undefined)
  const order = visible.filter((prop) => prop.type !== 'title').map((prop) => prop.id)

  function startColumnDrag(event: DragEvent, prop: Property) {
    event.stopPropagation()
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('application/x-syna-column', 'move')
    const header = event.currentTarget.closest('button')!
    const box = header.getBoundingClientRect()
    event.dataTransfer.setDragImage(header, event.clientX - box.left, event.clientY - box.top)
    setDragColumn(prop.id)
  }

  function columnDropTarget(event: DragEvent, prop: Property) {
    if (!canEdit || !dragColumn || prop.type === 'title' || prop.id === dragColumn) return
    const source = order.indexOf(dragColumn)
    if (source === -1) return
    const box = event.currentTarget.getBoundingClientRect()
    const after = event.clientX > box.left + box.width / 2
    const before = after ? (order[order.indexOf(prop.id) + 1] ?? null) : prop.id
    if (before !== dragColumn && before !== (order[source + 1] ?? null)) return before
  }

  function onHeaderDragOver(event: DragEvent, prop: Property) {
    if (!dragColumn) return
    event.stopPropagation()
    const before = columnDropTarget(event, prop)
    setDropBefore(before)
    if (before !== undefined) {
      event.preventDefault()
      event.dataTransfer.dropEffect = 'move'
    }
  }

  function endColumnDrag() {
    setDragColumn(null)
    setDropBefore(undefined)
  }

  function onHeaderDrop(event: DragEvent, prop: Property) {
    const before = columnDropTarget(event, prop)
    if (!dragColumn || before === undefined) return
    event.stopPropagation()
    event.preventDefault()
    controls.saveConfig({ visible_properties: moveVisible(order, dragColumn, before) })
    announce(t('announce.columnMoved'))
    endColumnDrag()
  }

  // --- Property dialogs ------------------------------------------------------

  const [editing, setEditing] = useState<Property | null>(null)
  const [converting, setConverting] = useState<{ prop: Property; type: PropertyType } | null>(null)
  const [adding, setAdding] = useState<{
    beforeId: string | null
    viewBeforeId: string | null
    anchor: string
  } | null>(null)
  const [setup, setSetup] = useState<PropertySetup | null>(null)
  const placeInView = usePlaceInView()

  function insert(prop: Property, side: 'left' | 'right') {
    const schema = database.properties
    const index = schema.findIndex((item) => item.id === prop.id)
    const beforeId = side === 'left' ? prop.id : (schema[index + 1]?.id ?? null)
    const viewIndex = order.indexOf(prop.id)
    const viewBeforeId = side === 'left' ? prop.id : (order[viewIndex + 1] ?? null)
    setAdding({ beforeId, viewBeforeId, anchor: prop.id })
  }

  // --- Render -----------------------------------------------------------------

  const selectedRows = useMemo(() => rows.filter((row) => selected.has(row.id)), [rows, selected])
  const allSelected = rows.length > 0 && selectedRows.length === rows.length
  const gridStyle = { '--cols': template, width: contentWidth + 'px' } as CSSProperties
  const dropLeft =
    dropBefore === null
      ? contentWidth - ADD_COLUMN
      : columns.find((column) => column.prop.id === dropBefore)?.left
  const menuRow = menuCell ? rows[menuCell.row] : undefined
  const menuProp = menuCell ? columns[menuCell.col]?.prop : undefined
  const menuValue = menuRow && menuProp ? cellValue(menuRow, menuProp) : undefined

  return (
    <>
      <ContextMenuPrimitive.Root
        onOpenChange={(openMenu) => {
          if (!openMenu) setMenuCell(null)
        }}
      >
        <ContextMenuPrimitive.Trigger asChild>
          <div
            ref={gridRef}
            role="grid"
            tabIndex={0}
            aria-label={controls.view.name}
            aria-rowcount={total + 1}
            aria-colcount={columns.length}
            aria-multiselectable
            aria-busy={loading || undefined}
            data-database-grid=""
            onKeyDown={onKeyDown}
            onCopy={onCopy}
            onPaste={(event) => void onPaste(event)}
            onContextMenu={(event) => {
              const cell = (event.target as HTMLElement).closest<HTMLElement>('[data-cell]')
              if (!cell) {
                event.preventDefault()
                return
              }
              const pos = { row: Number(cell.dataset.row), col: Number(cell.dataset.col) }
              store.set({ cursor: pos, anchor: null, editing: null })
              setMenuCell(pos)
            }}
            className="relative min-w-full text-sm outline-none [&:focus-visible_[aria-selected=true][data-cursor]]:ring-2"
            style={{ minWidth: '100%', width: `max(100%, ${contentWidth}px)` }}
          >
            {/* Column headers */}
            <div role="rowgroup" className="sticky top-0 z-30">
              <div
                role="row"
                aria-rowindex={1}
                className="grid h-[34px] border-y border-border bg-surface text-xs font-semibold text-fg-subtle"
                style={{
                  gridTemplateColumns: template,
                  width: gridStyle.width as string,
                  minWidth: '100%',
                }}
              >
                <div
                  role="columnheader"
                  className="sticky left-0 z-10 flex items-center justify-center bg-surface"
                >
                  {canEdit && rows.length ? (
                    <Checkbox
                      aria-label={t('rows.selectAll')}
                      checked={allSelected ? true : selectedRows.length ? 'indeterminate' : false}
                      onCheckedChange={(value) =>
                        setSelected(value === true ? new Set(rows.map((row) => row.id)) : new Set())
                      }
                      className={cn(
                        'size-3.5',
                        !selectedRows.length &&
                          'opacity-0 hover:opacity-100 focus-visible:opacity-100',
                      )}
                    />
                  ) : null}
                </div>
                {columns.map((column, index) => {
                  const sortIndex = config.sorts.findIndex(
                    (sort) => sort.property === column.prop.id,
                  )
                  const sorted = sortIndex === -1 ? undefined : config.sorts[sortIndex]!.direction
                  const canReorder = canEdit && column.prop.type !== 'title'
                  const dragging = dragColumn === column.prop.id
                  return (
                    <div
                      key={column.prop.id}
                      role="columnheader"
                      aria-colindex={index + 1}
                      aria-sort={sorted}
                      onDragOver={(event) => onHeaderDragOver(event, column.prop)}
                      onDragLeave={(event) => {
                        if (
                          dragColumn &&
                          !event.currentTarget.contains(event.relatedTarget as Node | null)
                        ) {
                          setDropBefore(undefined)
                        }
                      }}
                      onDrop={(event) => onHeaderDrop(event, column.prop)}
                      className={cn(
                        'group/header relative flex min-w-0 items-center border-r border-border bg-surface',
                        index === 0 && 'sticky z-10 shadow-[1px_0_0_var(--color-border)]',
                        dragging && 'opacity-50',
                      )}
                      style={index === 0 ? { left: GUTTER } : undefined}
                    >
                      <DropdownMenu
                        modal={false}
                        open={openColumnMenu === column.prop.id}
                        onOpenChange={(open) =>
                          setOpenColumnMenu((current) =>
                            open ? column.prop.id : current === column.prop.id ? null : current,
                          )
                        }
                      >
                        <DropdownMenuTrigger asChild>
                          <button
                            type="button"
                            className="flex h-full min-w-0 flex-1 cursor-pointer items-center gap-1.5 px-2 text-left transition-colors duration-(--duration-fast) hover:bg-subtle hover:text-fg data-[state=open]:bg-subtle data-[state=open]:text-fg"
                          >
                            <span className="relative grid size-3.5 shrink-0 place-items-center">
                              <TypeIcon
                                type={column.prop.type}
                                className={cn(
                                  'text-fg-disabled',
                                  canReorder && 'group-hover/header:invisible',
                                  dragging && 'invisible',
                                )}
                              />
                              {canReorder ? (
                                <span
                                  aria-hidden
                                  title={t('property.dragToMove')}
                                  data-column-drag-handle=""
                                  draggable
                                  // Keep Radix's pointerdown handler from canceling native drag.
                                  onPointerDown={(event) => event.stopPropagation()}
                                  onClick={() => setOpenColumnMenu(column.prop.id)}
                                  onDragStart={(event) => startColumnDrag(event, column.prop)}
                                  onDragEnd={endColumnDrag}
                                  className={cn(
                                    'absolute -inset-1 grid cursor-grab place-items-center rounded-sm text-fg-subtle group-hover/header:opacity-100 hover:bg-muted hover:text-fg active:cursor-grabbing',
                                    !dragging && 'opacity-0',
                                  )}
                                >
                                  <GripVertical className="pointer-events-none size-3.5" />
                                </span>
                              ) : null}
                            </span>
                            <span className="min-w-0 truncate">{column.prop.name}</span>
                            {column.lineLimit !== undefined && column.lineLimit !== 1 ? (
                              <span
                                aria-hidden
                                title={
                                  column.lineLimit === 'all'
                                    ? t('property.wrapIndicatorAll')
                                    : t('property.wrapIndicator', { limit: column.lineLimit })
                                }
                                className="ml-auto flex shrink-0 items-center gap-0.5 text-2xs text-fg-subtle"
                              >
                                <WrapText className="size-3" />
                                {column.lineLimit === 'all' ? null : column.lineLimit}
                              </span>
                            ) : null}
                            {sorted ? (
                              <span className="ml-auto text-2xs text-secondary-text" aria-hidden>
                                {sorted === 'ascending' ? '↑' : '↓'}
                                {config.sorts.length > 1 ? sortIndex + 1 : ''}
                              </span>
                            ) : null}
                          </button>
                        </DropdownMenuTrigger>
                        <PropertyMenu
                          prop={column.prop}
                          onEdit={() => setEditing(column.prop)}
                          onConvert={(type) => setConverting({ prop: column.prop, type })}
                          onInsert={(side) => insert(column.prop, side)}
                        />
                      </DropdownMenu>
                      {adding?.anchor === column.prop.id ? (
                        <Popover
                          open
                          onOpenChange={(openPopover) => (openPopover ? null : setAdding(null))}
                        >
                          <PopoverTrigger asChild>
                            <span aria-hidden className="absolute inset-0" />
                          </PopoverTrigger>
                          <PopoverContent className="w-auto p-0" align="start">
                            <AddProperty
                              beforeId={adding.beforeId}
                              viewBeforeId={adding.viewBeforeId}
                              onDone={() => setAdding(null)}
                              onSetup={(next) => {
                                setAdding(null)
                                setSetup(next)
                              }}
                            />
                          </PopoverContent>
                        </Popover>
                      ) : null}
                      {canEdit ? (
                        <span
                          role="separator"
                          aria-orientation="vertical"
                          aria-label={t('property.resize', { name: column.prop.name })}
                          onPointerDown={(event) => startResize(event, column.prop)}
                          className="absolute inset-y-0 -right-1 z-10 w-2 cursor-col-resize after:absolute after:inset-y-1.5 after:left-[3px] after:w-0.5 after:rounded-full after:bg-transparent after:transition-colors hover:after:bg-secondary"
                        />
                      ) : null}
                    </div>
                  )
                })}
                {canEdit ? (
                  <div
                    role="columnheader"
                    className="flex items-center justify-center border-r border-border"
                  >
                    <Popover
                      open={adding?.anchor === '__end'}
                      onOpenChange={(openPopover) =>
                        setAdding(
                          openPopover
                            ? { beforeId: null, viewBeforeId: null, anchor: '__end' }
                            : null,
                        )
                      }
                    >
                      <PopoverTrigger asChild>
                        <button
                          type="button"
                          aria-label={t('property.add')}
                          className="grid size-7 cursor-pointer place-items-center rounded-sm text-fg-subtle transition-colors duration-(--duration-fast) hover:bg-muted hover:text-fg"
                        >
                          <Plus aria-hidden className="size-4" />
                        </button>
                      </PopoverTrigger>
                      <PopoverContent className="w-auto p-0" align="end">
                        <AddProperty
                          onDone={() => setAdding(null)}
                          onSetup={(next) => {
                            setAdding(null)
                            setSetup(next)
                          }}
                        />
                      </PopoverContent>
                    </Popover>
                  </div>
                ) : null}
                <div role="presentation" />
              </div>
            </div>
            {dropLeft !== undefined ? (
              <div
                aria-hidden
                data-column-drop-indicator=""
                className="pointer-events-none absolute inset-y-0 z-40 w-0.5 -translate-x-1/2 rounded-full bg-secondary"
                style={{ left: dropLeft }}
              />
            ) : null}

            {/* Rows */}
            {loading ? (
              <TableSkeleton template={template} columns={columns.length} />
            ) : grouped && groupProp ? (
              <div ref={bodyRef} role="presentation">
                {sections.map((section) => (
                  <GroupSection
                    key={String(section.group.key)}
                    api={api}
                    groupProp={groupProp}
                    groupKey={section.group.key}
                    count={section.group.count}
                    start={section.start}
                    collapsed={collapsed.has(section.group.key)}
                    onToggle={() =>
                      setCollapsed((current) => {
                        const next = new Set(current)
                        if (next.has(section.group.key)) next.delete(section.group.key)
                        else next.add(section.group.key)
                        return next
                      })
                    }
                    onRows={reportSection}
                    selected={selected}
                    contentWidth={contentWidth}
                    results={groupResults(calc.data, section.group.key)}
                    calculating={calc.isFetching}
                    onAdd={
                      canEdit
                        ? () => {
                            const key = section.group.key
                            const value =
                              key === null
                                ? undefined
                                : groupProp.type === 'select' || groupProp.type === 'status'
                                  ? key
                                  : [key]
                            void addRow(value === undefined ? {} : { [groupProp.id]: value })
                          }
                        : undefined
                    }
                  />
                ))}
              </div>
            ) : (
              <div
                ref={bodyRef}
                role="rowgroup"
                className="relative"
                style={{ height: virtualizer.getTotalSize() }}
              >
                {items.map((item) => {
                  const row = flatRows[item.index]
                  const top = item.start - scrollMargin
                  const style: CSSProperties = {
                    position: 'absolute',
                    top: 0,
                    left: 0,
                    transform: `translateY(${top}px)`,
                  }
                  return row ? (
                    <TableRow
                      key={row.id}
                      api={api}
                      row={row}
                      index={item.index}
                      selected={selected.has(row.id)}
                      top={top}
                      width={contentWidth}
                      measureRow={virtualizer.measureElement}
                    />
                  ) : (
                    <PlaceholderRow
                      key={`placeholder-${item.index}`}
                      template={template}
                      columns={columns.length}
                      style={style}
                      index={item.index}
                    />
                  )
                })}
              </div>
            )}

            {!loading && !grouped && canEdit ? (
              <button
                type="button"
                onClick={() => void addRow()}
                className="sticky left-0 flex h-9 w-full max-w-[min(100%,var(--add-width))] cursor-pointer items-center gap-2 border-b border-border pl-3 text-sm text-fg-subtle transition-colors duration-(--duration-fast) hover:bg-subtle hover:text-fg"
                style={{ '--add-width': `${scroller?.clientWidth ?? 800}px` } as CSSProperties}
              >
                <Plus aria-hidden className="size-3.5" />
                {t('rows.new')}
              </button>
            ) : null}
            {!loading && !grouped ? (
              <CalculationsRow
                columns={columns}
                template={template}
                width={contentWidth}
                results={calc.data?.results}
                loading={calc.isFetching}
                gutter={GUTTER}
              />
            ) : null}
            {!loading && !grouped && rows.length === 0 && !flat.isFetching ? (
              <p className="sticky left-0 px-3 py-6 text-sm text-fg-subtle">
                {spec.filter || spec.search
                  ? t('empty.filtered')
                  : canEdit
                    ? t('empty.table')
                    : t('empty.tableReader')}
              </p>
            ) : null}
            {!loading && grouped && groups.length === 0 ? (
              <p className="sticky left-0 px-3 py-6 text-sm text-fg-subtle">
                {t('empty.filtered')}
              </p>
            ) : null}
          </div>
        </ContextMenuPrimitive.Trigger>
        <ContextMenuPrimitive.Portal>
          <ContextMenuPrimitive.Content
            collisionPadding={8}
            className={cn(menuSurfaceClasses, 'w-60')}
            onCloseAutoFocus={(event) => {
              event.preventDefault()
              focusGrid()
            }}
          >
            {menuRow ? (
              <>
                <ContextMenuPrimitive.Item
                  className={menuItemClasses}
                  onSelect={() => open(menuRow, 'peek')}
                >
                  <PanelRight aria-hidden />
                  {t('rows.open')}
                </ContextMenuPrimitive.Item>
                <ContextMenuPrimitive.Item
                  className={menuItemClasses}
                  onSelect={() => open(menuRow, 'page')}
                >
                  <Maximize2 aria-hidden />
                  {t('rows.openPage')}
                </ContextMenuPrimitive.Item>
                {menuProp && quickFilter(menuProp, menuValue) ? (
                  <>
                    <ContextMenuPrimitive.Separator className={menuSeparatorClasses} />
                    <ContextMenuPrimitive.Item
                      className={menuItemClasses}
                      disabled={controls.filterSavePending}
                      onSelect={() =>
                        controls.setFilter(
                          appendLeaf(config.filter, quickFilter(menuProp, menuValue)!),
                        )
                      }
                    >
                      {t('filter.quickOnly', { name: menuProp.name })}
                    </ContextMenuPrimitive.Item>
                    {quickFilter(menuProp, menuValue, true) ? (
                      <ContextMenuPrimitive.Item
                        className={menuItemClasses}
                        disabled={controls.filterSavePending}
                        onSelect={() =>
                          controls.setFilter(
                            appendLeaf(config.filter, quickFilter(menuProp, menuValue, true)!),
                          )
                        }
                      >
                        {t('filter.quickExclude', { name: menuProp.name })}
                      </ContextMenuPrimitive.Item>
                    ) : null}
                  </>
                ) : null}
                {canEdit ? (
                  <>
                    <ContextMenuPrimitive.Separator className={menuSeparatorClasses} />
                    <ContextMenuPrimitive.Item
                      className={menuItemClasses}
                      onSelect={() => void actions.duplicateRow(menuRow)}
                    >
                      {t('rows.duplicate')}
                    </ContextMenuPrimitive.Item>
                    <ContextMenuPrimitive.Item
                      className={cn(
                        menuItemClasses,
                        'text-danger-text data-highlighted:bg-danger-soft',
                      )}
                      onSelect={() => {
                        const targets = selected.has(menuRow.id) ? selectedRows : [menuRow]
                        setSelected(new Set())
                        void actions.trashRows(targets)
                      }}
                    >
                      {selected.has(menuRow.id) && selectedRows.length > 1
                        ? t('rows.trashSelected', { count: selectedRows.length })
                        : t('rows.trash')}
                    </ContextMenuPrimitive.Item>
                  </>
                ) : null}
              </>
            ) : null}
          </ContextMenuPrimitive.Content>
        </ContextMenuPrimitive.Portal>
      </ContextMenuPrimitive.Root>

      {canEdit && selectedRows.length ? (
        <SelectionBar rows={selectedRows} onClear={() => setSelected(new Set())} />
      ) : null}
      {editing ? <PropertyDialog target={editing} onClose={() => setEditing(null)} /> : null}
      {converting ? (
        <ConvertDialog
          prop={converting.prop}
          type={converting.type}
          onClose={() => setConverting(null)}
        />
      ) : null}
      {setup ? (
        <PropertyDialog
          target={setup}
          onClose={() => setSetup(null)}
          onCreated={(prop) => placeInView(prop, setup.viewBeforeId)}
        />
      ) : null}
    </>
  )
}

function appendLeaf(
  filter: import('../model/types').FilterNode | null,
  leaf: import('../model/types').FilterLeaf,
) {
  if (!filter) return { and: [leaf] }
  if ('and' in filter) return { and: [...filter.and, leaf] }
  return { and: [filter, leaf] }
}

export function cellId(databaseId: string, row: number, col: number): string {
  return `cell-${databaseId.slice(0, 8)}-${row}-${col}`
}

// --- Rows ----------------------------------------------------------------------

const TableRow = memo(function TableRow({
  api,
  row,
  index,
  selected,
  top,
  width,
  measureRow,
}: {
  api: TableApi
  row: Row
  index: number
  selected: boolean
  /** Offset of a virtual row; rows of groups flow in place. */
  top?: number
  width: number
  measureRow?: (row: HTMLDivElement | null) => void
}) {
  const { t } = useTranslation('databases')
  const { database, cells, openRow } = useDatabaseContext()
  const open = useContext(OpenRowContext) === row.id
  const slice = parseSlice(useRowSlice(api.store, index))
  const { columns, template, canEdit } = api
  const editingOverflow = slice.editing !== null && columns[slice.editing]?.lineLimit !== undefined
  return (
    <div
      ref={measureRow}
      role="row"
      aria-rowindex={index + 2}
      aria-selected={selected || undefined}
      data-row-id={row.id}
      data-database-row-id={row.id}
      data-row-open={open || undefined}
      data-index={measureRow ? index : undefined}
      className={cn(
        'group/row grid border-b border-border bg-surface transition-colors duration-(--duration-fast)',
        editingOverflow && 'relative z-20',
        api.variableHeight ? 'min-h-9' : 'h-9',
        selected || open ? 'bg-secondary-soft' : 'hover:bg-subtle',
      )}
      style={{
        ...(top === undefined
          ? {}
          : { position: 'absolute', top: 0, left: 0, transform: `translateY(${top}px)` }),
        gridTemplateColumns: template,
        width,
        minWidth: '100%',
      }}
    >
      <div
        role="gridcell"
        className={cn(
          'sticky left-0 z-10 flex items-center justify-center',
          selected || open ? 'bg-secondary-soft' : 'bg-surface group-hover/row:bg-subtle',
        )}
      >
        {canEdit ? (
          <Checkbox
            aria-label={t('rows.select', { title: row.title || t('untitled') })}
            checked={selected}
            onClick={(event) => {
              event.preventDefault()
              api.toggleSelect(row, index, event.shiftKey)
            }}
            className={cn(
              'size-3.5',
              !selected && 'opacity-0 group-hover/row:opacity-100 focus-visible:opacity-100',
            )}
          />
        ) : null}
      </div>
      {columns.map((column, col) => {
        const prop = column.prop
        const value = cellValue(row, prop)
        const isCursor = slice.cursor === col
        const inRange = slice.range !== null && col >= slice.range[0] && col <= slice.range[1]
        const isEditing = slice.editing === col
        const pinned = col === 0
        return (
          <div
            key={prop.id}
            id={cellId(database.id, index, col)}
            role="gridcell"
            aria-colindex={col + 1}
            aria-selected={isCursor || inRange || undefined}
            aria-readonly={
              !canEdit ||
              ![
                'title',
                'text',
                'number',
                'select',
                'multi_select',
                'status',
                'date',
                'checkbox',
                'url',
                'email',
                'phone',
                'person',
                'files',
                'relation',
              ].includes(prop.type) ||
              undefined
            }
            data-cell=""
            data-row={index}
            data-col={col}
            data-cursor={isCursor || undefined}
            onMouseDown={(event) => api.onCellDown(event, index, col)}
            onMouseEnter={(event) => api.onCellEnter(event, index, col)}
            onDoubleClick={() => api.onCellDouble(index, col)}
            onClick={(event) => {
              if (prop.type === 'checkbox' && canEdit && !event.shiftKey)
                api.toggleCheckbox(index, col)
            }}
            className={cn(
              'relative flex min-w-0 gap-1.5 border-r border-border px-2',
              column.wraps ? 'items-start py-1.5 leading-5' : 'items-center',
              !column.wraps && !(isEditing && editingOverflow) && 'overflow-hidden',
              pinned && 'sticky z-10 font-medium shadow-[1px_0_0_var(--color-border)]',
              pinned &&
                (selected || open ? 'bg-secondary-soft' : 'bg-surface group-hover/row:bg-subtle'),
              inRange && 'bg-secondary-soft/70',
              isCursor && 'z-[11] shadow-[inset_0_0_0_2px_var(--color-focus)]',
              isCursor && pinned && 'shadow-[inset_0_0_0_2px_var(--color-focus)]',
              prop.type === 'checkbox' && canEdit && 'cursor-pointer',
              !isEditing && 'select-none',
            )}
            style={pinned ? { left: GUTTER } : undefined}
          >
            {pinned && row.icon ? (
              <span aria-hidden className="shrink-0 text-sm">
                {row.icon}
              </span>
            ) : null}
            {prop.type === 'sub_pages' ? (
              <SubpagesCell row={row} value={value} />
            ) : (
              <CellDisplay
                prop={prop}
                value={value}
                ctx={cells}
                wrap={column.wraps && column.lineLimit === undefined}
                lineLimit={column.lineLimit}
                onOpenRelation={(target) => openRow(target, 'page')}
                className={pinned && !row.title ? 'text-fg-subtle' : undefined}
              />
            )}
            {pinned && !row.title && !isEditing ? (
              <span className="truncate text-fg-subtle">{t('untitled')}</span>
            ) : null}
            {pinned ? (
              <button
                type="button"
                tabIndex={-1}
                onMouseDown={(event) => event.stopPropagation()}
                onClick={(event) => {
                  event.stopPropagation()
                  api.open(row, event.metaKey || event.ctrlKey ? 'page' : 'peek')
                }}
                className="ml-auto hidden h-6 shrink-0 cursor-pointer items-center gap-1 rounded-xs border border-border-strong bg-raised px-1.5 text-xs font-semibold text-fg-muted shadow-control group-hover/row:inline-flex hover:text-fg pointer-coarse:inline-flex"
              >
                <PanelRight aria-hidden className="size-3" />
                {t('rows.open')}
              </button>
            ) : null}
            {isEditing ? (
              <CellEditor
                prop={prop}
                value={value}
                initial={slice.initial}
                rowLevel={row.level_rank}
                onChange={(display, options) => api.commit(index, col, display, options)}
                onClose={api.closeEditor}
                onRestoreFocus={api.focusGrid}
              />
            ) : null}
          </div>
        )
      })}
      {canEdit ? <div role="presentation" className="border-r border-border" /> : null}
      <div role="presentation" />
    </div>
  )
})

function PlaceholderRow({
  template,
  columns,
  style,
  index,
}: {
  template: string
  columns: number
  style: CSSProperties
  index: number
}) {
  return (
    <div
      role="row"
      aria-rowindex={index + 2}
      aria-busy
      className="grid h-9 w-full border-b border-border"
      style={{ ...style, gridTemplateColumns: template, minWidth: '100%' }}
    >
      <div role="presentation" />
      {Array.from({ length: columns }, (_, col) => (
        <div key={col} role="presentation" className="flex items-center px-2">
          <Skeleton className={col === 0 ? 'w-3/4' : 'w-1/2'} />
        </div>
      ))}
    </div>
  )
}

function TableSkeleton({ template, columns }: { template: string; columns: number }) {
  const { t } = useTranslation('databases')
  return (
    <div aria-busy role="presentation">
      <span className="sr-only">{t('rows.loading')}</span>
      {Array.from({ length: 8 }, (_, row) => (
        <div
          key={row}
          className="grid h-9 border-b border-border"
          style={{ gridTemplateColumns: template }}
        >
          <div />
          {Array.from({ length: Math.max(1, columns) }, (_, col) => (
            <div key={col} className="flex items-center px-2">
              <Skeleton style={{ width: `${40 + ((row * 7 + col * 13) % 45)}%` }} />
            </div>
          ))}
        </div>
      ))}
    </div>
  )
}

// --- Groups --------------------------------------------------------------------

function GroupSection({
  api,
  groupProp,
  groupKey,
  count,
  start,
  collapsed,
  onToggle,
  onRows,
  selected,
  contentWidth,
  results,
  calculating,
  onAdd,
}: {
  api: TableApi
  groupProp: Property
  groupKey: GroupKey
  count: number
  start: number
  collapsed: boolean
  onToggle: () => void
  onRows: (key: GroupKey, rows: Row[]) => void
  selected: Set<string>
  contentWidth: number
  /** The calculations over the rows of this group. */
  results: CalculationResult[] | undefined
  calculating: boolean
  onAdd?: () => void
}) {
  const { t } = useTranslation('databases')
  const { database, learnUsers } = useDatabaseContext()
  const { spec } = useViewControls()
  const query = useRows(database.id, spec, {
    group: groupKey,
    pageSize: GROUP_PAGE,
    enabled: !collapsed,
  })
  const rows = useMemo(() => flattenRows(query.data), [query.data])
  useEffect(() => {
    if (!query.isPlaceholderData) onRows(groupKey, rows)
  }, [groupKey, rows, query.isPlaceholderData, onRows])
  useEffect(() => {
    const users = query.data?.pages.flatMap((page) => page.users) ?? []
    if (users.length) learnUsers(users)
  }, [query.data, learnUsers])
  const Chevron = collapsed ? ChevronRight : ChevronDown
  return (
    <div role="rowgroup">
      <div role="row" className="sticky left-0 flex h-10 w-fit items-end pb-1">
        <div role="rowheader" className="flex items-center gap-1.5 pl-1">
          <button
            type="button"
            aria-expanded={!collapsed}
            onClick={onToggle}
            className="flex h-7 cursor-pointer items-center gap-1.5 rounded-sm pr-2 pl-1 text-sm font-semibold hover:bg-muted"
          >
            <Chevron aria-hidden className="size-3.5 text-fg-subtle" />
            <GroupLabel prop={groupProp} groupKey={groupKey} />
            <span className="text-xs font-medium text-fg-subtle tabular-nums">{count}</span>
          </button>
          {onAdd ? (
            <button
              type="button"
              aria-label={t('rows.newIn')}
              onClick={onAdd}
              className="grid size-6 cursor-pointer place-items-center rounded-sm text-fg-subtle hover:bg-muted hover:text-fg"
            >
              <Plus aria-hidden className="size-3.5" />
            </button>
          ) : null}
        </div>
      </div>
      {!collapsed ? (
        <div className="border-t border-border">
          {query.isPending ? (
            <div className="flex h-9 items-center px-3" style={{ width: contentWidth }}>
              <Skeleton className="w-40" />
            </div>
          ) : null}
          {rows.map((row, offset) => (
            <TableRow
              key={`${row.id}`}
              api={api}
              row={row}
              index={start + offset}
              selected={selected.has(row.id)}
              width={contentWidth}
            />
          ))}
          {query.hasNextPage ? (
            <button
              type="button"
              onClick={() => void query.fetchNextPage()}
              disabled={query.isFetchingNextPage}
              className="sticky left-0 flex h-9 cursor-pointer items-center gap-2 pl-3 text-sm text-fg-subtle hover:text-fg"
            >
              {t('rows.loadMore', { count: Math.min(GROUP_PAGE, count - rows.length) })}
            </button>
          ) : null}
          {onAdd ? (
            <button
              type="button"
              onClick={onAdd}
              className="sticky left-0 flex h-9 cursor-pointer items-center gap-2 pl-3 text-sm text-fg-subtle hover:text-fg"
            >
              <Plus aria-hidden className="size-3.5" />
              {t('rows.new')}
            </button>
          ) : null}
          <CalculationsRow
            columns={api.columns}
            template={api.template}
            width={contentWidth}
            results={results}
            loading={calculating}
            gutter={GUTTER}
          />
        </div>
      ) : null}
    </div>
  )
}
