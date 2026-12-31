import type { Schemas } from '@/api/client'
import {
  OpenRowContext,
  RevealRowContext,
  useReportEmptyView,
  useReportRows,
} from '../row/navigation'
import { useQueryClient } from '@tanstack/react-query'
import {
  ChevronDown,
  ChevronRight,
  GripVertical,
  ListTree,
  Maximize2,
  PanelRight,
  Plus,
  WrapText,
} from 'lucide-react'
import { ContextMenu as ContextMenuPrimitive } from 'radix-ui'
import { createPortal } from 'react-dom'
import {
  createContext,
  memo,
  useCallback,
  useContext,
  useEffect,
  useEffectEvent,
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
import { identityFor } from '@/components/ui/Avatar'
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
import { useToastHandle } from '@/lib/toast'
import { historyDirection, historyOrder } from '@/lib/historyShortcut'
import type { HistoryDirection } from '@/lib/historyShortcut'
import { useHeldPhone } from '@/lib/layout'
import { flattenRows, invalidateRows, useCalculations, useRows, useSubItems } from '../api'
import { RowButton } from '../automation/RowButton'
import { AutomationPreviewContext } from '../automation/preview'
import { CellDisplay } from '../components/CellDisplay'
import { SubpagesCell } from '../components/SubpagesCell'
import { CellEditor, isInlineType } from '../components/CellEditor'
import type { Direction } from '../components/CellEditor'
import { GroupLabel } from '../components/GroupLabel'
import {
  LoadMoreGroupRows,
  RetryRows,
  ShowMoreRows,
  useGroupRows,
  useLoadMoreRows,
  usePagedRows,
  useRowWindow,
} from '../components/RowPaging'
import { useVirtualRows } from '../components/useVirtualRows'
import { TypeIcon, tintOf } from '../components/look'
import { useAnnounce } from '../components/Announcer'
import { useCanAddRows, useCanEditView, useDatabaseContext } from '../context'
import { valuesForFilter, quickFilter } from '../model/filters'
import { inRange, keyAction, pasteTargets } from '../model/grid'
import {
  cellSource,
  clipboardCell,
  planPaste,
  readClipboard,
  writeClipboard,
} from '../model/spreadsheet'
import type { CellSource, planFill } from '../model/spreadsheet'
import type { CellPos } from '../model/grid'
import { groupResults, usableCalculations } from '../model/calculations'
import type { CalculationResult } from '../model/calculations'
import { newRowInGroup } from '../model/groups'
import { columnWrapLimit, isEditable, subItemsOf } from '../model/types'
import type { GroupKey, Property, PropertyType, QueryGroup, Row, WrapLimit } from '../model/types'
import { defaultColumnWidth } from '../model/layout'
import { cellValue, rowAgent, sameCellValue, writeValueOf } from '../model/values'
import { orderGroups } from '../model/viewState'
import { AddProperty } from '../properties/AddProperty'
import { uniquePropertyName } from '../properties/names'
import type { PropertySetup } from '../properties/AddProperty'
import { ConvertDialog } from '../properties/ConvertDialog'
import { AiPropertyDialog } from '../properties/AiPropertyDialog'
import { PropertyDialog } from '../properties/PropertyDialog'
import { PropertyMenu } from '../properties/PropertyMenu'
import { StatusRulesDialog } from '../properties/StatusRulesDialog'
import { useDefaultTemplate } from '../useNewRow'
import { useViewControls } from '../viewContext'
import { useCellDrag } from './cellDrag'
import { useCellPresence, useRowPeople } from '../cellPresence'
import type { CellPerson } from '../cellPresence'
import type { EditingCell } from './gridStore'
import { GridStore, parseSlice, useGridState, useRowSlice } from './gridStore'
import { databaseHistory, latestLocalRow, recordHistory, writeHistoryCells } from './history'
import type { HistoryChange, HistoryStep } from './history'
import { CalculationsRow } from './CalculationsRow'
import { SelectionBar } from './SelectionBar'
import { useReportSelection } from '../ask/selection'
import { usePlaceInView } from '../properties/AddProperty'
import { PasteGhostRows, PastePopover } from './PastePreview'
import type { PastePlan } from './PastePreview'
import { useFillDrag } from './useFillDrag'

export const GUTTER = 36
export const ROW_HEIGHT = 36
const ADD_COLUMN = 44
const HEADER_HEIGHT = 34
const PAGE_SIZE = 100
const GROUP_PAGE = 50
const CONFIRM_NEW_ROWS = 3

interface Column {
  prop: Property
  width: number
  left: number
  wraps: boolean
  lineLimit: WrapLimit | undefined
  /** Stays in sight while the table scrolls sideways; `edge`: the last that does. */
  frozen: boolean
  edge: boolean
}

/** What the rows ask of the table, kept stable so that rows only re-render when they change. */
interface TableApi {
  store: GridStore
  columns: Column[]
  canEdit: boolean
  variableHeight: boolean
  onCellDown: (event: MouseEvent, row: number, col: number) => void
  onCellEnter: (event: MouseEvent, row: number, col: number) => void
  onCellClick: (event: MouseEvent, row: number, col: number) => void
  onFillDown: (event: PointerEvent) => void
  phone: boolean
  commit: (
    editor: EditingCell,
    display: unknown,
    options?: { close?: boolean; move?: Direction; afterClose?: boolean },
  ) => void
  isDraftMoving: (editor: EditingCell) => boolean
  closeEditor: (move?: Direction) => void
  focusGrid: () => void
  open: (row: Row, mode?: 'peek' | 'page') => void
  toggleSelect: (row: Row, index: number, shift: boolean) => void
  toggleCheckbox: (row: number, col: number) => void
}

/** Where a row is now, the nearest to `near` when groups show it twice; null when it is gone. */
function nearestRow(rows: Row[], id: string | undefined, near: number): number | null {
  if (id === undefined) return null
  if (rows[near]?.id === id) return near
  let found: number | null = null
  rows.forEach((row, index) => {
    if (row.id !== id) return
    if (found === null || Math.abs(index - near) < Math.abs(found - near)) found = index
  })
  return found
}

function rowsBetween(rows: Row[], from: number, to: number): string[] {
  return rows.slice(Math.min(from, to), Math.max(from, to) + 1).map((row) => row.id)
}

/** Whether two lists hold the same rows, in whatever order. */
function sameRows(before: string[], after: string[]): boolean {
  if (before.length !== after.length) return false
  const sorted = after.toSorted()
  return before.toSorted().every((id, index) => id === sorted[index])
}

const gridTemplate = 'var(--live-cols, var(--cols))'

function columnTemplate(widths: number[], canEdit: boolean) {
  return `${GUTTER}px ${widths.map((width) => `${width}px`).join(' ')}${canEdit ? ` ${ADD_COLUMN}px` : ''} minmax(0, 1fr)`
}

function widthOf(prop: Property, widths: Record<string, number>): number {
  return widths[prop.id] ?? defaultColumnWidth(prop.type)
}

interface Tree {
  /** How deep each row shown stands under the first level. */
  depths: Map<string, number>
  /** The property that lists the sub-items of a row. */
  subItems: Property
  open: Set<string>
  toggle: (rowId: string) => void
}

const TreeContext = createContext<Tree | null>(null)

/** The indent of a row in a table of sub-items, and the arrow that opens those it holds. */
function TreeToggle({ row, tree }: { row: Row; tree: Tree }) {
  const { t } = useTranslation('databases')
  const held = cellValue(row, tree.subItems)
  const count = Array.isArray(held) ? held.length : 0
  const open = tree.open.has(row.id)
  const Chevron = open ? ChevronDown : ChevronRight
  return (
    <span
      className="flex shrink-0 justify-end"
      style={{ width: 20 + (tree.depths.get(row.id) ?? 0) * 20 }}
    >
      {count ? (
        <button
          type="button"
          tabIndex={-1}
          aria-expanded={open}
          aria-label={t('nesting.toggle', { title: row.title || t('untitled'), count })}
          onMouseDown={(event) => event.stopPropagation()}
          onClick={(event) => {
            event.stopPropagation()
            tree.toggle(row.id)
          }}
          className="grid size-5 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-muted hover:text-fg"
        >
          <Chevron aria-hidden className="size-3.5" />
        </button>
      ) : null}
    </span>
  )
}

/** The table layout: a spreadsheet of the rows, edited in place, read from the keyboard. */
export function TableView({
  scroller,
  horizontalScroller = scroller,
}: {
  scroller: HTMLElement | null
  horizontalScroller?: HTMLElement | null
}) {
  const { t } = useTranslation('databases')
  const context = useDatabaseContext()
  const { database, canEdit, actions, cells, me, learnUsers, shownIn } = context
  // Widths and the order of columns are settings of the view shown.
  const canEditView = useCanEditView()
  const canAddRows = useCanAddRows()
  const controls = useViewControls()
  const { config, visible, spec, saved } = controls
  const announce = useAnnounce()
  const { show } = useToastHandle()
  const grouped = Boolean(spec.group_by)
  const groupProp = grouped
    ? database.properties.find((prop) => prop.id === spec.group_by)
    : undefined

  // Items and sub-items: rows open onto those they hold, on tables that are not grouped.
  const parentProp = database.properties.find((prop) => prop.id === config.nest_by)
  const subItems = grouped ? null : subItemsOf(parentProp, database.properties)
  const nestBy = subItems ? parentProp!.id : null
  const rootSpec = useMemo(() => (nestBy ? { ...spec, roots_by: nestBy } : spec), [spec, nestBy])
  const [openRows, setOpenRows] = useState<string[]>([])
  const toggleOpen = useCallback(
    (id: string) =>
      setOpenRows((current) =>
        current.includes(id) ? current.filter((item) => item !== id) : [...current, id],
      ),
    [],
  )

  // --- Data ------------------------------------------------------------------

  const revealRow = useContext(RevealRowContext)
  const [newRowId, setNewRowId] = useState<string | null>(null)
  const revealId = newRowId ?? revealRow?.id
  const { key, count, ensureVisible, showMore } = useRowWindow(
    database.id,
    rootSpec,
    config.row_limit,
  )
  const pageSize = config.row_limit ?? PAGE_SIZE
  const flat = useRows(database.id, rootSpec, { pageSize, enabled: !grouped })
  const groupsQuery = useRows(database.id, spec, { pageSize: 1, enabled: grouped })
  const loading = grouped ? groupsQuery.isPending : flat.isPending
  const {
    rows: firstRows,
    loaded: loadedFlatRows,
    total: flatTotal,
  } = usePagedRows(
    flat,
    grouped ? undefined : count,
    !grouped && revealRow?.seek ? revealRow.id : undefined,
  )
  const children = useSubItems(database.id, spec, nestBy, openRows)
  const tree = useMemo(() => {
    if (!nestBy || !subItems) return null
    const rows: Row[] = []
    const depths = new Map<string, number>()
    const walk = (level: Row[], depth: number) => {
      for (const row of level) {
        // A row under two parents, or under itself, shows once.
        if (depths.has(row.id)) continue
        depths.set(row.id, depth)
        rows.push(row)
        if (openRows.includes(row.id)) walk(children.get(row.id) ?? [], depth + 1)
      }
    }
    walk(firstRows, 0)
    return { rows, depths, subItems, open: new Set(openRows), toggle: toggleOpen }
  }, [nestBy, subItems, firstRows, children, openRows, toggleOpen])
  const flatRows = tree?.rows ?? firstRows
  const sentinel = useLoadMoreRows(flat, !grouped && count === undefined)
  const flatRevealIndex =
    !grouped && revealId ? loadedFlatRows.findIndex((row) => row.id === revealId) : -1
  useEffect(() => {
    if (flatRevealIndex >= 0 && !flat.isPlaceholderData) ensureVisible(flatRevealIndex + 1)
  }, [flatRevealIndex, flat.isPlaceholderData, ensureVisible])
  useEffect(() => {
    const users = flat.data?.pages.flatMap((page) => page.users) ?? []
    if (users.length) learnUsers(users)
  }, [flat.data, learnUsers])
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
    const sections = []
    for (const group of groups) {
      const rows =
        collapsed.has(group.key) || !group.count ? [] : (sectionRows.get(group.key) ?? [])
      sections.push({ group, start, rows })
      start += rows.length
    }
    return sections
  }, [groups, collapsed, sectionRows])
  const rows = useMemo(
    () => (grouped ? sections.flatMap((section) => section.rows) : flatRows),
    [grouped, sections, flatRows],
  )
  useReportRows(
    flatRows,
    flat.isError ? null : { spec: rootSpec, pageSize },
    0,
    !grouped && !flat.isPlaceholderData,
  )
  useReportEmptyView(
    grouped &&
      !loading &&
      !groupsQuery.isPlaceholderData &&
      (groupsQuery.isError || groups.every((group) => !group.count || collapsed.has(group.key))),
  )
  const total = grouped
    ? Math.max(
        groups.reduce((sum, group) => sum + (collapsed.has(group.key) ? 0 : group.count), 0),
        rows.length,
      )
    : flatTotal
  const revealIndex = revealRow ? rows.findIndex((row) => row.id === revealRow.id) : -1
  const rowsRef = useRef(rows)
  useLayoutEffect(() => {
    rowsRef.current = rows
  }, [rows])

  // --- Columns ---------------------------------------------------------------

  const [viewportWidth, setViewportWidth] = useState(0)
  useLayoutEffect(() => {
    if (!horizontalScroller) return
    const measure = () => setViewportWidth(horizontalScroller.clientWidth)
    measure()
    // A width change can rewrap rows and resize the viewport itself.
    let frame = 0
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(measure)
    })
    observer.observe(horizontalScroller)
    return () => {
      observer.disconnect()
      cancelAnimationFrame(frame)
    }
  }, [horizontalScroller])
  // Leave room to see the scrolling cells beside the pinned title in narrow views.
  const titleWidthLimit =
    viewportWidth > 0 ? Math.max(1, Math.floor(((viewportWidth - GUTTER) * 2) / 3)) : Infinity
  const columns = useMemo(() => {
    let left = GUTTER
    const columns: Column[] = []
    for (const prop of visible) {
      const lineLimit = columnWrapLimit(config, prop)
      const wraps = lineLimit === undefined ? config.wrap_cells : lineLimit !== 1
      const width = Math.min(
        widthOf(prop, config.property_widths),
        prop.type === 'title' ? titleWidthLimit : Infinity,
      )
      columns.push({ prop, width, left, wraps, lineLimit, frozen: false, edge: false })
      left += width
    }
    // Columns frozen wider than the limit would leave nothing to scroll: the title alone stays.
    let last = Math.max(
      0,
      columns.findIndex((column) => column.prop.id === config.frozen),
    )
    if (last && columns[last]!.left + columns[last]!.width - GUTTER > titleWidthLimit) last = 0
    columns.forEach((column, index) => {
      column.frozen = index <= last
      column.edge = index === last
    })
    return columns
  }, [visible, config, titleWidthLimit])
  const wrappedColumns = columns.filter((column) => column.wraps)
  const variableHeight = wrappedColumns.length > 0
  const rowLayout = wrappedColumns
    .map(({ prop, lineLimit }) => {
      const width = widthOf(prop, saved.property_widths)
      return `${prop.id}:${prop.type === 'title' ? Math.min(width, titleWidthLimit) : width}:${lineLimit}`
    })
    .join(',')
  const columnsRef = useRef(columns)
  useLayoutEffect(() => {
    columnsRef.current = columns
  }, [columns])
  const contentWidth =
    GUTTER + columns.reduce((sum, column) => sum + column.width, 0) + (canEdit ? ADD_COLUMN : 0)
  const template = columnTemplate(
    columns.map(({ width }) => width),
    canEdit,
  )

  // --- Grid state ------------------------------------------------------------

  const store = useMemo(() => new GridStore(), [])
  const phone = useHeldPhone(useGridState(store, ({ editing }) => editing !== null))
  const drag = useCellDrag(store)
  const gridRef = useRef<HTMLDivElement>(null)
  const headerRef = useRef<HTMLDivElement>(null)
  const rowScrollers = useMemo(() => new Map<GroupKey | undefined, (index: number) => void>(), [])
  const sectionsRef = useRef(sections)
  useLayoutEffect(() => {
    sectionsRef.current = sections
  }, [sections])
  const [selected, setSelected] = useState<Set<string>>(() => new Set())
  const lastSelected = useRef<number | null>(null)
  const queryClient = useQueryClient()
  const history = databaseHistory(queryClient, database.id, database.workspace_id)
  const replayHistory = useCallback(
    (direction: HistoryDirection, target?: HistoryStep) =>
      actions.replayHistory(direction, target, announce),
    [actions, announce],
  )
  // Only contiguous versions acknowledged by our own saves can advance an editor's snapshot.
  const afterMenu = useRef<(() => void) | null>(null)
  const [menuCell, setMenuCell] = useState<CellPos | null>(null)
  const [pendingPaste, setPendingPaste] = useState<PastePlan | null>(null)
  const [pasteReport, setPasteReport] = useState<Pick<PastePlan, 'anchor' | 'issues'> | null>(null)
  const viewSpec = useRef(spec)
  useLayoutEffect(() => {
    viewSpec.current = spec
  }, [spec])
  const pressedCell = useRef<CellPos | null>(null)

  // The others at this table, and where the person is, for them.
  useCellPresence({
    me: me.id,
    enabled: context.workspace.kind !== 'personal',
    subscribe: store.subscribe,
    where: () => {
      const { cursor } = store.get()
      const row = cursor && rowsRef.current[cursor.row]
      const column = cursor && columnsRef.current[cursor.col]
      return row && column ? { rowId: row.id, propertyId: column.prop.id } : null
    },
    writing: () => store.get().editing !== null,
  })

  // --- Sticky header ---------------------------------------------------

  useLayoutEffect(() => {
    const header = headerRef.current
    if (!header || !scroller || !horizontalScroller || scroller === horizontalScroller) return
    // Sticky positioning uses the table's horizontal viewport. Follow the page's
    // vertical scroll while keeping the header bounded by the bottom of the grid.
    const positionHeader = () => {
      const top = scroller.getBoundingClientRect().top + scroller.clientTop
      header.style.top = `${Math.max(0, top - horizontalScroller.getBoundingClientRect().top)}px`
    }
    positionHeader()
    scroller.addEventListener('scroll', positionHeader, { passive: true })
    const observer = new ResizeObserver(positionHeader)
    observer.observe(scroller.firstElementChild ?? scroller)
    observer.observe(horizontalScroller)
    return () => {
      scroller.removeEventListener('scroll', positionHeader)
      observer.disconnect()
      header.style.removeProperty('top')
    }
  }, [scroller, horizontalScroller])

  // --- Helpers ---------------------------------------------------------------

  const focusGrid = useCallback(() => {
    gridRef.current?.focus({ preventScroll: true })
  }, [])

  const scrollToCell = useCallback(
    (pos: CellPos) => {
      const section = grouped
        ? sectionsRef.current.find(
            ({ start, rows }) => pos.row >= start && pos.row < start + rows.length,
          )
        : undefined
      rowScrollers.get(section?.group.key)?.(pos.row - (section?.start ?? 0))
      const column = columnsRef.current[pos.col]
      if (!horizontalScroller || !column || column.frozen) return
      const edge = columnsRef.current.findLast((item) => item.frozen)
      const pinned = edge ? edge.left + edge.width : GUTTER
      const left = column.left
      const right = left + column.width
      if (left - horizontalScroller.scrollLeft < pinned)
        horizontalScroller.scrollTo?.({ left: left - pinned })
      else if (right - horizontalScroller.scrollLeft > horizontalScroller.clientWidth)
        horizontalScroller.scrollTo?.({ left: right - horizontalScroller.clientWidth })
    },
    [grouped, horizontalScroller, rowScrollers],
  )

  const shownRows = useRef(rows)
  useLayoutEffect(() => {
    const before = shownRows.current
    shownRows.current = rows
    const { cursor, editing } = store.get()
    if (editing) {
      const { row: snapshotRow, prop } = editing.snapshot
      const section = sections.find(({ group }) => group.key === editing.groupKey)
      const sectionOffset = section?.rows.findIndex((item) => item.id === snapshotRow.id) ?? -1
      const row =
        section && sectionOffset >= 0
          ? section.start + sectionOffset
          : rows.findIndex((item) => item.id === snapshotRow.id)
      const groupKey =
        sectionOffset >= 0
          ? editing.groupKey
          : sections.find(({ start, rows }) => row >= start && row < start + rows.length)?.group.key
      const col =
        columns[editing.col]?.prop.id === prop.id
          ? editing.col
          : columns.findIndex((column) => column.prop.id === prop.id)
      if (canEdit && row >= 0 && col >= 0 && columns[col]?.prop.type === prop.type) {
        if (row !== editing.row || col !== editing.col || groupKey !== editing.groupKey) {
          store.set({ cursor: { row, col }, editing: { ...editing, row, col, groupKey } })
          scrollToCell({ row, col })
        }
        return
      }
      store.set({ editing: null })
      if (document.activeElement === document.body) focusGrid()
      show({
        title: t('spreadsheet.skipped', { count: 1 }),
        description: t('spreadsheet.editConflict'),
      })
    }
    if (!cursor) return
    // Rows others added, moved or took away above: the cursor stays on its row, or the next
    // key would write in another one. A range follows only while it is of the same rows.
    const { anchor } = store.get()
    const moved = (at: CellPos) => nearestRow(rows, before[at.row]?.id, at.row)
    const row = moved(cursor)
    const anchorRow = anchor && moved(anchor)
    const kept =
      anchor &&
      row !== null &&
      anchorRow !== null &&
      Math.max(cursor.col, anchor.col) < columns.length &&
      sameRows(rowsBetween(before, cursor.row, anchor.row), rowsBetween(rows, row, anchorRow))
    const to =
      rows.length && columns.length
        ? {
            row: Math.min(row ?? cursor.row, rows.length - 1),
            col: Math.min(cursor.col, columns.length - 1),
          }
        : null
    if (
      to?.row !== cursor.row ||
      to.col !== cursor.col ||
      (anchor && (!kept || anchorRow !== anchor.row))
    )
      store.set({ cursor: to, anchor: kept ? { ...anchor, row: anchorRow } : null })
  }, [rows, sections, columns, canEdit, focusGrid, scrollToCell, show, store, t])

  const moveTo = useCallback(
    (to: CellPos, extend = false) => {
      const { cursor, anchor } = store.get()
      store.set({ cursor: to, anchor: extend ? (anchor ?? cursor ?? to) : null, editing: null })
      scrollToCell(to)
    },
    [store, scrollToCell],
  )

  const focusRow = useCallback(
    (index: number, groupKey?: GroupKey, groupIndex = index) => {
      store.set({ cursor: { row: index, col: 0 }, anchor: null, editing: null })
      rowScrollers.get(groupKey)?.(groupIndex)
      focusGrid()
    },
    [store, rowScrollers, focusGrid],
  )

  const revealed = useRef<string | null>(null)
  useLayoutEffect(() => {
    if (!revealRow) {
      revealed.current = null
      return
    }
    const revealKey = `${revealRow.id}:${revealRow.restoreFocus}`
    if (revealIndex < 0 || revealed.current === revealKey || !columns.length || !scroller) return
    revealed.current = revealKey
    if (!revealRow.restoreFocus) {
      scrollToCell({ row: revealIndex, col: 0 })
      return
    }
    const { cursor } = store.get()
    if (cursor && rows[cursor.row]?.id === revealRow.id) scrollToCell(cursor)
    else moveTo({ row: revealIndex, col: Math.min(cursor?.col ?? 0, columns.length - 1) })
    focusGrid()
  }, [
    columns.length,
    focusGrid,
    moveTo,
    revealIndex,
    revealRow,
    rows,
    scroller,
    scrollToCell,
    store,
  ])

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
      changes: HistoryChange[],
      sources?: CellSource[],
      appended?: Schemas['SpreadsheetCell'][],
      defaults?: Record<string, unknown>,
    ) => writeHistoryCells(actions.writeCells, changes, { sources, appended, defaults }),
    [actions],
  )

  const recordWrite = useCallback(
    (changes: HistoryChange[], editor?: EditingCell) => {
      const edits = changes.filter(
        ({ row, prop, display, expectedValue = actions.currentCellValue(row, prop) }) =>
          !sameCellValue(prop, expectedValue, display),
      )
      if (!edits.length) return
      void actions.editCells(edits, {
        skipUnchanged: false,
        onSkipped: (result) => {
          if (editor && store.get().editing?.snapshot === editor.snapshot)
            store.set({ editing: null })
          if (!result.failed)
            show({
              title: t('spreadsheet.skipped', { count: result.skipped.length }),
              description: t('spreadsheet.editConflict'),
            })
        },
      })
    },
    [actions, show, t, store],
  )

  const commit = useCallback(
    (
      editor: EditingCell,
      display: unknown,
      options: { close?: boolean; move?: Direction; afterClose?: boolean } = {},
    ) => {
      const active = store.get().editing
      const sameEditor = active?.snapshot === editor.snapshot
      if (!sameEditor && !options.afterClose) return
      const { row, prop, value } = editor.snapshot
      recordWrite([{ row, prop, expectedValue: value ?? null, display }], editor)
      editor.snapshot.value = display
      if (!sameEditor) return
      if (options.close) {
        store.set({ editing: null })
        focusGrid()
        step(options.move)
      } else {
        store.set({ editing: { ...active } })
      }
    },
    [recordWrite, store, focusGrid, step],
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
      if (history.busy || !row || !column || column.prop.type !== 'checkbox' || !canEdit) return
      const next = actions.currentCellValue(row, column.prop) !== true
      recordWrite([{ row, prop: column.prop, display: next }])
      announce(t(next ? 'announce.checked' : 'announce.unchecked', { name: column.prop.name }))
    },
    [history, actions, recordWrite, canEdit, announce, t],
  )

  const startEdit = useCallback(
    (pos: CellPos, initial?: string) => {
      const column = columnsRef.current[pos.col]
      const row = rowsRef.current[pos.row]
      if (history.busy || !row || !column || !canEdit || !isEditable(column.prop)) return
      const snapshot = { row, prop: column.prop, value: actions.currentCellValue(row, column.prop) }
      const groupKey = sectionsRef.current.find(
        ({ start, rows }) => pos.row >= start && pos.row < start + rows.length,
      )?.group.key
      store.set({
        cursor: pos,
        anchor: null,
        editing: { ...pos, initial, snapshot, groupKey },
      })
    },
    [store, canEdit, history, actions],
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

  // --- New rows --------------------------------------------------------------

  const defaultTemplate = useDefaultTemplate()
  const addRow = useCallback(
    async (extra: Record<string, unknown> = {}, focus = true) => {
      const values = {
        ...valuesForFilter(config.filter, database.properties, me.id, shownIn),
        ...extra,
      }
      const row = await actions.createRow({
        title: '',
        values,
        template_id: defaultTemplate ?? null,
      })
      if (!row || !focus) return
      setNewRowId(row.id)
      // The row shows once the lists re-render: wait for it, a frame at a time.
      let frames = 0
      const focusNew = () => {
        const index = rowsRef.current.findIndex((item) => item.id === row.id)
        if (index === -1) {
          if ((frames += 1) < 120) requestAnimationFrame(focusNew)
          else setNewRowId((current) => (current === row.id ? null : current))
          return
        }
        setNewRowId((current) => (current === row.id ? null : current))
        const pos = { row: index, col: 0 }
        scrollToCell(pos)
        startEdit(pos)
      }
      requestAnimationFrame(focusNew)
      announce(t('announce.rowAdded'))
    },
    [
      defaultTemplate,
      config.filter,
      database.properties,
      me.id,
      shownIn,
      actions,
      scrollToCell,
      startEdit,
      announce,
      t,
    ],
  )

  // --- Keyboard and clipboard -----------------------------------------------

  function cellsInSelection(): { row: Row; prop: Property; index: number; col: number }[] {
    const range = store.selection()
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
    recordWrite(
      targets.map(({ row, prop }) => ({
        row,
        prop,
        display:
          prop.type === 'title'
            ? ''
            : prop.type === 'checkbox'
              ? false
              : ['multi_select', 'person', 'relation', 'page', 'mention', 'files'].includes(
                    prop.type,
                  )
                ? []
                : null,
      })),
    )
    if (targets.length) announce(t('announce.cleared', { count: targets.length }))
  }

  const applyFill = useCallback(
    async ({ changes, conflicts, skipped, inputs }: ReturnType<typeof planFill>) => {
      if (history.busy || (!changes.length && !skipped)) return
      history.setBusy(true)
      try {
        await history.pending
        const { entries, skipped: failed, revisions, undoTokens } = await write(changes, inputs)
        const entry: HistoryStep | undefined = entries.length
          ? { entries, revisions, undoTokens, at: historyOrder() }
          : undefined
        if (entry) recordHistory(history, entry)
        const toast = show({
          title: t('spreadsheet.filled', { count: entries.length }),
          description:
            failed.length || conflicts.length
              ? t('spreadsheet.skipped', { count: skipped + failed.length })
              : skipped
                ? t('spreadsheet.fillSkipped', { count: skipped })
                : undefined,
          action: conflicts.length
            ? {
                label: t('spreadsheet.showSkipped'),
                onClick: () =>
                  setPasteReport({
                    anchor:
                      gridRef.current?.querySelector(
                        `[data-cell][data-row="${conflicts[0]!.row}"][data-col="${conflicts[0]!.col}"]`,
                      ) ?? null,
                    issues: conflicts,
                  }),
              }
            : entry
              ? {
                  label: t('undo'),
                  onClick: () => {
                    focusGrid()
                    void replayHistory('undo', entry)
                  },
                }
              : undefined,
        })
        if (entry) entry.toast = toast
      } finally {
        history.setBusy(false)
      }
    },
    [history, write, focusGrid, replayHistory, show, t],
  )
  const fill = useFillDrag(store, gridRef, scroller, horizontalScroller, applyFill)
  const onFillDown = useCallback(
    (event: PointerEvent) => {
      if (!history.busy) {
        fill(
          event,
          () => ({
            rows: rowsRef.current,
            props: columnsRef.current.map(({ prop }) => prop),
          }),
          cells,
        )
      }
    },
    [history, fill, cells],
  )

  const api = useMemo<TableApi>(
    () => ({
      store,
      columns,
      canEdit,
      variableHeight,
      phone,
      onCellDown: (event, row, col) => {
        pressedCell.current = null
        if (event.button !== 0 || !event.currentTarget.contains(event.target as Node)) return
        if ((event.target as HTMLElement).closest('a, button, input, textarea, [data-fill-handle]'))
          return
        const { cursor, anchor, editing } = store.get()
        if (editing?.row === row && editing.col === col) return
        event.preventDefault()
        // Blurring the previous editor commits its draft before moving the cursor.
        focusGrid()
        const position = { row, col }
        if (event.shiftKey && cursor) {
          store.set({ anchor: anchor ?? cursor, cursor: position, editing: null })
        } else {
          store.set({ cursor: position, anchor: null, editing: null })
          pressedCell.current = position
          drag.start()
        }
      },
      onCellEnter: (event, row, col) => {
        if (!drag.active()) return
        const start = pressedCell.current
        if (start && (start.row !== row || start.col !== col)) pressedCell.current = null
        drag.enter(event, row, col)
      },
      onCellClick: (event, row, col) => {
        const start = pressedCell.current
        pressedCell.current = null
        drag.end()
        if (
          !start ||
          start.row !== row ||
          start.col !== col ||
          event.shiftKey ||
          store.get().anchor
        )
          return
        if (columns[col]?.prop.type === 'checkbox') toggleCheckbox(row, col)
        else startEdit({ row, col })
      },
      onFillDown,
      commit,
      isDraftMoving: (editor) => {
        const active = store.get().editing
        return (
          active?.snapshot === editor.snapshot &&
          (rowsRef.current[active.row]?.id !== editor.snapshot.row.id ||
            columnsRef.current[active.col]?.prop.id !== editor.snapshot.prop.id ||
            columnsRef.current[active.col]?.prop.type !== editor.snapshot.prop.type)
        )
      },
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
      canEdit,
      variableHeight,
      phone,
      focusGrid,
      startEdit,
      onFillDown,
      commit,
      closeEditor,
      open,
      toggleSelect,
      toggleCheckbox,
    ],
  )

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
    const direction = historyDirection(event.nativeEvent)
    if (canEdit && direction) {
      event.preventDefault()
      void replayHistory(direction)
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
    if (history.busy && ['clear', 'addRow'].includes(action.kind)) {
      event.preventDefault()
      return
    }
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
        if (canAddRows) void addRow()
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
      case 'exit':
        if (state.anchor || state.copied) {
          event.preventDefault()
          store.set({ anchor: null, copied: null })
        } else if (selected.size) {
          event.preventDefault()
          setSelected(new Set())
        }
        break
      default:
        break
    }
  }

  function isUntouchedEditor(target: EventTarget) {
    if (!(target instanceof HTMLElement) || !target.closest('[data-grid-clipboard="true"]'))
      return false
    if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement)
      return target.selectionStart === target.selectionEnd
    return true
  }

  function copySelection(event: ClipboardEvent | globalThis.ClipboardEvent) {
    if (!event.clipboardData) return
    const targets = cellsInSelection()
    if (!targets.length) return
    event.preventDefault()
    event.stopPropagation()
    const matrix: string[][] = []
    let current = -1
    for (const cell of targets) {
      if (cell.index !== current) {
        matrix.push([])
        current = cell.index
      }
      matrix.at(-1)!.push(clipboardCell(cell.prop, cellValue(cell.row, cell.prop), cells))
    }
    store.set({ copied: store.selection() })
    writeClipboard(
      event.clipboardData,
      matrix,
      targets.map(({ row, prop }) => cellSource(row, prop)),
    )
    announce(t('announce.copied', { count: targets.length }))
  }

  async function applyPaste(plan: PastePlan, append: boolean) {
    if (history.busy) return
    setPendingPaste(null)
    focusGrid()
    history.setBusy(true)
    try {
      await history.pending
      const existing = plan.accepted.filter((cell) => plan.rows[cell.row])
      const appended = append ? plan.accepted.filter((cell) => !plan.rows[cell.row]) : []
      const { entries, revisions, created, skipped, undoTokens } = await write(
        existing.map(({ row, prop, value, sources }) => ({
          row: { ...plan.rows[row]!, version: latestLocalRow(history, plan.rows[row]!).version },
          prop,
          display: value,
          sources,
        })),
        plan.inputs,
        appended.map(({ row, prop, value, sources }) => ({
          append_index: row,
          property_id: prop.id,
          value: writeValueOf(prop, value) ?? null,
          sources,
        })),
        plan.defaults,
      )
      const issues = plan.issues.filter((cell) => append || cell.row < plan.rows.length)
      const targets = [...existing, ...appended]
      if (!grouped) {
        const failed = new Set(skipped)
        const lastWritten = targets.findLast((_, index) => !failed.has(index))
        if (lastWritten) ensureVisible(lastWritten.row + 1)
      }
      for (const index of skipped) {
        const { row, col, prop } = targets[index]!
        issues.push({ row, col, prop, reason: 'writeFailed' })
      }
      const applied =
        entries.length +
        appended.length -
        skipped.filter((index) => index >= existing.length).length
      issues.sort((a, b) => a.row - b.row || a.col - b.col)
      const title = t('announce.pasted', { count: applied })
      const summary = [
        created.length ? t('spreadsheet.rowsAdded', { count: created.length }) : '',
        issues.length ? t('spreadsheet.skipped', { count: issues.length }) : '',
      ]
        .filter(Boolean)
        .join(' · ')
      const entry: HistoryStep = { entries, created, revisions, undoTokens, at: historyOrder() }
      if (entries.length || created.length) recordHistory(history, entry)
      const action = issues.length
        ? {
            label: t('spreadsheet.showSkipped'),
            onClick: () => setPasteReport({ ...plan, issues }),
          }
        : entries.length || created.length
          ? {
              label: t('undo'),
              onClick: () => {
                focusGrid()
                void replayHistory('undo', entry)
              },
            }
          : undefined
      entry.toast = show({ title, description: summary || undefined, action })
    } finally {
      history.setBusy(false)
    }
  }

  async function pasteSelection(event: ClipboardEvent | globalThis.ClipboardEvent) {
    if (!canEdit || !event.clipboardData) return
    const clipboard = readClipboard(event.clipboardData)
    if (!clipboard?.data.length) return
    const { data, sources: inputs } = clipboard
    event.preventDefault()
    event.stopPropagation()
    if (
      history.busy ||
      pendingPaste ||
      loading ||
      (grouped ? groupsQuery.isPlaceholderData : flat.isPlaceholderData)
    )
      return
    const cursor = store.get().cursor ?? { row: 0, col: 0 }
    const selection = store.range()
    const props = columnsRef.current.map(({ prop }) => prop)
    if (!props.length) return
    store.set({ editing: null, cursor })
    focusGrid()
    const anchor =
      gridRef.current?.querySelector<HTMLElement>(
        `[data-cell][data-row="${cursor.row}"][data-col="${cursor.col}"]`,
      ) ?? gridRef.current
    const targets = pasteTargets(data, cursor, selection, { rows: Infinity, cols: props.length })
    if (!targets.length) return
    let end = targets.at(-1)!.row + 1
    let destination = grouped ? rowsRef.current : loadedFlatRows
    const defaults = valuesForFilter(config.filter, database.properties, me.id, shownIn)
    if (grouped && end > destination.length && groupProp) {
      const expanded = sections.filter((section) => !collapsed.has(section.group.key))
      const lastGroup = expanded.at(-1)
      if (lastGroup && expanded.every((section) => section.rows.length >= section.group.count)) {
        Object.assign(defaults, newRowInGroup(groupProp, lastGroup.group.key))
      } else {
        end = destination.length
        show({ title: t('spreadsheet.loadGroupRows') })
      }
    }
    if (!grouped && end > destination.length && flat.hasNextPage) {
      history.setBusy(true)
      try {
        let more = true
        while (more && end > destination.length) {
          const result = await flat.fetchNextPage({ cancelRefetch: false })
          if (viewSpec.current !== spec) return
          if (result.isError) {
            show({ title: t('spreadsheet.loadRowsFailed'), tone: 'error' })
            return
          }
          const next = flattenRows(result.data)
          if (next.length <= destination.length) {
            if (result.hasNextPage) {
              show({ title: t('spreadsheet.loadRowsFailed'), tone: 'error' })
              return
            }
            break
          }
          destination = next
          more = result.hasNextPage
        }
      } finally {
        history.setBusy(false)
      }
    }
    const offsets: number[] = []
    let offset = 0
    for (const line of data) {
      offsets.push(offset)
      offset += line.length
    }
    const single = data.length === 1 && data[0]!.length === 1
    const planned = planPaste(
      targets
        .filter((target) => target.row < end)
        .map((target) => ({
          ...target,
          source: inputs.length
            ? single
              ? 0
              : offsets[target.row - cursor.row]! + target.col - cursor.col
            : undefined,
        })),
      destination,
      props,
      cells,
      inputs,
      database.properties,
    )
    const plan: PastePlan = {
      ...planned,
      inputs,
      rowCount: end - cursor.row,
      rows: destination,
      props,
      defaults,
      anchor,
    }
    if (plan.newRows.length > CONFIRM_NEW_ROWS) setPendingPaste(plan)
    else if (plan.accepted.length || plan.issues.length) await applyPaste(plan, true)
  }

  const handlePageClipboard = useEffectEvent((event: globalThis.ClipboardEvent) => {
    if (
      !event.clipboardData ||
      event.defaultPrevented ||
      !gridRef.current ||
      document.activeElement !== gridRef.current
    )
      return
    // Some browsers dispatch a clipboard command at the document rather than a focused div.
    if (event.type === 'copy') copySelection(event)
    else void pasteSelection(event)
  })
  useEffect(() => {
    const handle = (event: globalThis.ClipboardEvent) => handlePageClipboard(event)
    document.addEventListener('copy', handle)
    document.addEventListener('paste', handle)
    return () => {
      document.removeEventListener('copy', handle)
      document.removeEventListener('paste', handle)
    }
  }, [])

  // --- Column resize and reorder -------------------------------------------

  const cancelResize = useRef<(() => void) | null>(null)
  useEffect(() => () => cancelResize.current?.(), [])

  function startResize(event: PointerEvent, prop: Property) {
    event.preventDefault()
    event.stopPropagation()
    const grid = gridRef.current
    const index = columns.findIndex((column) => column.prop.id === prop.id)
    const column = columns[index]
    if (!grid || !column) return
    cancelResize.current?.()
    const startX = event.clientX
    const startWidth = column.width
    const widths = columns.map(({ width }) => width)
    let width = startWidth
    const onMove = (move: globalThis.PointerEvent) => {
      width = Math.max(80, Math.min(1000, Math.round(startWidth + move.clientX - startX)))
      const displayed = prop.type === 'title' ? Math.min(width, titleWidthLimit) : width
      // Update the shared tracks without rebuilding rows or cells during the drag.
      widths[index] = displayed
      grid.style.setProperty('--live-cols', columnTemplate(widths, canEdit))
      grid.style.setProperty('--live-width', `${contentWidth - startWidth + displayed}px`)
    }
    const stop = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      window.removeEventListener('pointercancel', clear)
      document.body.style.cursor = ''
    }
    const clear = () => {
      stop()
      grid.style.removeProperty('--live-cols')
      grid.style.removeProperty('--live-width')
      cancelResize.current = null
    }
    const onUp = async () => {
      stop()
      try {
        if (width !== startWidth && canEditView) {
          await actions.updateView(controls.view.id, {
            set_property_width: { property_id: prop.id, width },
          })
        }
      } finally {
        if (cancelResize.current === clear) clear()
      }
    }
    cancelResize.current = clear
    document.body.style.cursor = 'col-resize'
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', clear)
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
    if (!canEditView || !dragColumn || prop.type === 'title' || prop.id === dragColumn) return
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
    void actions
      .updateView(controls.view.id, {
        move_visible_property: { property_id: dragColumn, before_id: before },
      })
      .then((view) => {
        if (view) announce(t('announce.columnMoved'))
      })
    endColumnDrag()
  }

  // --- Property dialogs ------------------------------------------------------

  const [editing, setEditing] = useState<Property | null>(null)
  const [instructing, setInstructing] = useState<Property | null>(null)
  const [moving, setMoving] = useState<Property | null>(null)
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

  function restoreAddPropertyFocus(event: Event) {
    // The popover can finish closing after the user has opened a column menu.
    if (document.activeElement !== document.body) event.preventDefault()
  }

  // --- Render -----------------------------------------------------------------

  const selectedRows = useMemo(() => rows.filter((row) => selected.has(row.id)), [rows, selected])
  useReportSelection(useMemo(() => selectedRows.map((row) => row.id), [selectedRows]))
  const allSelected = rows.length > 0 && selectedRows.length === rows.length
  const gridStyle = {
    '--cols': template,
    '--table-width': `${contentWidth}px`,
    width: 'max(100%, var(--live-width, var(--table-width)))',
  } as CSSProperties
  const dropLeft =
    dropBefore === null
      ? contentWidth - ADD_COLUMN
      : columns.find((column) => column.prop.id === dropBefore)?.left
  const menuRow = menuCell ? rows[menuCell.row] : undefined
  const menuProp = menuCell ? columns[menuCell.col]?.prop : undefined
  const menuValue = menuRow && menuProp ? cellValue(menuRow, menuProp) : undefined
  const closePaste = () => {
    setPendingPaste(null)
    setPasteReport(null)
    focusGrid()
  }

  return (
    <>
      {pendingPaste || pasteReport ? (
        <PastePopover
          plan={pendingPaste ?? pasteReport!}
          confirmation={
            pendingPaste
              ? { plan: pendingPaste, apply: (append) => void applyPaste(pendingPaste, append) }
              : undefined
          }
          onClose={closePaste}
        />
      ) : null}
      <FillFeedback store={store} />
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
            aria-rowcount={total === undefined ? -1 : total + 1}
            aria-colcount={columns.length}
            aria-multiselectable
            aria-busy={loading || undefined}
            data-database-grid=""
            onKeyDown={onKeyDown}
            onCopy={(event) => {
              if (event.target === event.currentTarget || isUntouchedEditor(event.target))
                copySelection(event)
            }}
            onPaste={(event) => {
              if (event.target === event.currentTarget || isUntouchedEditor(event.target))
                void pasteSelection(event)
            }}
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
            style={gridStyle}
          >
            {/* Column headers */}
            <div ref={headerRef} role="rowgroup" className="sticky top-0 z-30">
              <div
                role="row"
                aria-rowindex={1}
                className="grid h-[34px] border-y border-border bg-surface text-xs font-semibold text-fg-subtle"
                style={{ gridTemplateColumns: gridTemplate }}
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
                          'opacity-0 hover:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100',
                      )}
                    />
                  ) : null}
                </div>
                {columns.map((column, index) => {
                  const sortIndex = config.sorts.findIndex(
                    (sort) => sort.property === column.prop.id,
                  )
                  const sorted = sortIndex === -1 ? undefined : config.sorts[sortIndex]!.direction
                  const canReorder = canEditView && column.prop.type !== 'title'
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
                        column.frozen && 'sticky z-10',
                        column.edge && 'shadow-[1px_0_0_var(--color-border)]',
                        dragging && 'opacity-50',
                      )}
                      style={column.frozen ? { left: column.left } : undefined}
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
                          onAggregate={() =>
                            setSetup({
                              type: 'rollup',
                              name: uniquePropertyName(t('types.rollup'), database.properties),
                              relationId: column.prop.id,
                              beforeId:
                                database.properties[
                                  database.properties.findIndex(
                                    (prop) => prop.id === column.prop.id,
                                  ) + 1
                                ]?.id ?? null,
                              viewBeforeId: order[order.indexOf(column.prop.id) + 1] ?? null,
                            })
                          }
                          onConvert={(type) => setConverting({ prop: column.prop, type })}
                          onInstructions={() => setInstructing(column.prop)}
                          onMoves={() => setMoving(column.prop)}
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
                          <PopoverContent
                            className="w-auto p-0"
                            align="start"
                            onCloseAutoFocus={restoreAddPropertyFocus}
                          >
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
                      {canEditView ? (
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
                      <PopoverContent
                        className="w-auto p-0"
                        align="end"
                        onCloseAutoFocus={restoreAddPropertyFocus}
                      >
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
              <TableSkeleton template={gridTemplate} columns={columns.length} />
            ) : grouped && groupProp ? (
              <div role="presentation">
                {sections.map((section, order) => (
                  <GroupSection
                    key={String(section.group.key)}
                    api={api}
                    groupProp={groupProp}
                    group={section.group}
                    order={order}
                    start={section.start}
                    revealId={revealId}
                    scroller={scroller}
                    rowScrollers={rowScrollers}
                    rowLayout={rowLayout}
                    focusRow={focusRow}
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
                    results={groupResults(calc.data, section.group.key)}
                    calculating={calc.isFetching}
                    onAdd={
                      canEdit
                        ? () => void addRow(newRowInGroup(groupProp, section.group.key))
                        : undefined
                    }
                  />
                ))}
              </div>
            ) : (
              <TreeContext.Provider value={tree}>
                <TableRows
                  api={api}
                  scroller={scroller}
                  rows={flatRows}
                  selected={selected}
                  rowScrollers={rowScrollers}
                  rowLayout={rowLayout}
                />
              </TreeContext.Provider>
            )}

            {!loading && !grouped && count !== undefined ? (
              <ShowMoreRows
                key={key}
                query={flat}
                shown={firstRows.length}
                total={flatTotal}
                count={count}
                onShowMore={showMore}
                focusRow={focusRow}
              />
            ) : (
              <>
                {!grouped && !loading ? <div ref={sentinel} aria-hidden className="h-px" /> : null}
                <RetryRows query={grouped ? groupsQuery : flat} />
              </>
            )}

            {pendingPaste ? (
              <PasteGhostRows
                plan={pendingPaste}
                template={template}
                width={contentWidth}
                cells={cells}
              />
            ) : null}
            {!loading && !grouped && canAddRows ? (
              <button
                type="button"
                onClick={() => void addRow()}
                className="sticky left-0 flex h-9 w-full max-w-[min(100%,var(--add-width))] cursor-pointer items-center gap-2 border-b border-border pl-3 text-sm text-fg-subtle transition-colors duration-(--duration-fast) hover:bg-subtle hover:text-fg"
                style={
                  {
                    '--add-width': `${viewportWidth || 800}px`,
                  } as CSSProperties
                }
              >
                <Plus aria-hidden className="size-3.5" />
                {t('rows.new')}
              </button>
            ) : null}
            {!loading && !grouped ? (
              <CalculationsRow
                columns={columns}
                template={gridTemplate}
                results={calc.data?.results}
                loading={calc.isFetching}
              />
            ) : null}
            {!loading &&
            (grouped
              ? groups.length === 0 && !groupsQuery.isError
              : rows.length === 0 && !flat.isFetching && !flat.isError) ? (
              <p className="sticky left-0 px-3 py-6 text-sm text-fg-subtle">
                {spec.filter || spec.narrow?.length || spec.search
                  ? t('empty.filtered')
                  : canAddRows
                    ? t('empty.table')
                    : t('empty.tableReader')}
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
              afterMenu.current?.()
              afterMenu.current = null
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
                {canAddRows && nestBy ? (
                  <ContextMenuPrimitive.Item
                    className={menuItemClasses}
                    onSelect={() => {
                      setOpenRows((current) =>
                        current.includes(menuRow.id) ? current : [...current, menuRow.id],
                      )
                      // Once the menu gave the focus back: the name is typed right away.
                      afterMenu.current = () =>
                        void addRow({ [nestBy]: [menuRow.id] }).then(() =>
                          invalidateRows(queryClient, database.id),
                        )
                    }}
                  >
                    <ListTree aria-hidden />
                    {t('nesting.add')}
                  </ContextMenuPrimitive.Item>
                ) : null}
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
                {canAddRows ? (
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
      {instructing ? (
        <AiPropertyDialog prop={instructing} onClose={() => setInstructing(null)} />
      ) : null}
      {moving ? <StatusRulesDialog prop={moving} onClose={() => setMoving(null)} /> : null}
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

type RowScrollers = Map<GroupKey | undefined, (index: number) => void>

const TableRows = memo(function TableRows({
  api,
  rows,
  start = 0,
  groupKey,
  selected,
  scroller,
  rowScrollers,
  rowLayout,
  order,
}: {
  api: TableApi
  rows: Row[]
  start?: number
  groupKey?: GroupKey
  selected: Set<string>
  scroller: HTMLElement | null
  rowScrollers: RowScrollers
  rowLayout: string
  order?: number
}) {
  const editedRowId = useGridState(api.store, ({ editing }) =>
    editing?.groupKey === groupKey ? editing?.snapshot.row.id : undefined,
  )
  const keepIndex = editedRowId ? rows.findIndex((row) => row.id === editedRowId) : -1
  const { bodyRef, virtualizer, items, height, scrollMargin } = useVirtualRows<HTMLDivElement>({
    scroller,
    rows,
    rowHeight: ROW_HEIGHT,
    keepIndex,
    headerHeight: HEADER_HEIGHT,
    layoutKey: rowLayout,
    positionKey: order,
  })

  useLayoutEffect(() => {
    if (!scroller) return
    rowScrollers.set(groupKey, (index) => virtualizer.scrollToIndex(index, { align: 'auto' }))
    return () => {
      rowScrollers.delete(groupKey)
    }
  }, [groupKey, rowScrollers, scroller, virtualizer])

  return (
    <div
      ref={bodyRef}
      role={groupKey === undefined ? 'rowgroup' : 'presentation'}
      className="relative [overflow-anchor:none]"
      style={{ height }}
    >
      {items.map(({ index, start: top }) => (
        <div
          key={rows[index]!.id}
          ref={virtualizer.measureElement}
          data-index={index}
          role="presentation"
          className="absolute inset-x-0 top-0"
          style={{ transform: `translateY(${top - scrollMargin}px)` }}
        >
          <TableRow
            api={api}
            row={rows[index]!}
            index={start + index}
            groupKey={groupKey}
            selected={selected.has(rows[index]!.id)}
          />
        </div>
      ))}
    </div>
  )
})

const namesOf = (people: CellPerson[]) => people.map((person) => person.name).join(', ')

/** The cursor of others on a cell: its outline and their names, across its upper edge. */
function PeopleHere({ people, first }: { people: CellPerson[]; first: boolean }) {
  return (
    <span
      aria-hidden
      data-people-here=""
      style={{ '--person': `var(--identity-${identityFor(people[0]!.name)})` } as CSSProperties}
      className="pointer-events-none absolute inset-0 z-[12] shadow-[inset_0_0_0_1.5px_var(--person)]"
    >
      <span
        className={cn(
          'absolute right-0 max-w-full truncate rounded-xs bg-(--person) px-1 py-0.5 text-2xs leading-none font-semibold text-on-identity',
          // The header would cover it on the first row.
          first ? 'top-0' : '-top-2',
        )}
      >
        {namesOf(people)}
      </span>
    </span>
  )
}

const TableRow = memo(function TableRow({
  api,
  row,
  index,
  groupKey,
  selected,
}: {
  api: TableApi
  row: Row
  index: number
  groupKey?: GroupKey
  selected: boolean
}) {
  const { t } = useTranslation('databases')
  const { database, cells, openRow } = useDatabaseContext()
  const open = useContext(OpenRowContext) === row.id
  const tree = useContext(TreeContext)
  const simulated = useContext(AutomationPreviewContext).get(row.id)
  const slice = parseSlice(useRowSlice(api.store, index))
  const people = useRowPeople(row.id)
  const { columns, canEdit, phone } = api
  const preview = useGridState(api.store, (state) => state.fill?.preview.get(index))
  const editor = useGridState(api.store, ({ editing }) =>
    editing?.snapshot.row.id === row.id && editing.groupKey === groupKey ? editing : null,
  )
  const tint = tintOf(row, 'row')
  const editingInline = Boolean(!phone && editor && isInlineType(editor.snapshot.prop))
  return (
    <div
      role="row"
      aria-rowindex={index + 2}
      aria-selected={selected || undefined}
      data-row-id={row.id}
      data-database-row-id={row.id}
      data-row-open={open || undefined}
      data-automation-preview={simulated ? '' : undefined}
      className={cn(
        'group/row grid border-b border-border bg-surface transition-colors duration-(--duration-fast)',
        api.variableHeight || editingInline ? 'min-h-9' : 'h-9',
        selected || open || simulated ? 'bg-secondary-soft' : (tint ?? 'hover:bg-subtle'),
      )}
      style={{ gridTemplateColumns: gridTemplate }}
    >
      <div
        role="gridcell"
        className={cn(
          'sticky left-0 z-10 flex items-center justify-center',
          selected || open ? 'bg-secondary-soft' : (tint ?? 'bg-surface group-hover/row:bg-subtle'),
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
              !selected &&
                'opacity-0 group-hover/row:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100',
            )}
          />
        ) : null}
      </div>
      {columns.map((column, col) => {
        const prop = column.prop
        const value = cellValue(row, prop)
        const isCursor = slice.cursor === col
        const selectedCell = slice.range !== null && col >= slice.range[0] && col <= slice.range[1]
        const isEditing =
          canEdit && editor?.snapshot.prop.id === prop.id && editor.snapshot.prop.type === prop.type
        const future = preview?.get(col)
        const forecast = simulated && Object.hasOwn(simulated.values, prop.id)
        const suggestion =
          row.automation_suggestions && Object.hasOwn(row.automation_suggestions, prop.id)
        const suggestedValue = forecast
          ? simulated.values[prop.id]
          : row.automation_suggestions?.[prop.id]
        const inline = isEditing && editingInline
        const copied = slice.copied && inRange(slice.copied, index, col)
        const showHandle = canEdit && col === slice.handle
        const pinned = col === 0
        const here = people.filter((person) => person.propertyId === prop.id)
        return (
          <div
            key={prop.id}
            id={cellId(database.id, index, col)}
            role="gridcell"
            aria-colindex={col + 1}
            aria-selected={isCursor || selectedCell || undefined}
            aria-readonly={!canEdit || !isEditable(prop) || undefined}
            aria-description={
              here.length ? t('cell.peopleHere', { names: namesOf(here) }) : undefined
            }
            data-cell=""
            data-row={index}
            data-col={col}
            data-cursor={isCursor || undefined}
            onMouseDown={(event) => api.onCellDown(event, index, col)}
            onMouseEnter={(event) => api.onCellEnter(event, index, col)}
            onClick={(event) => api.onCellClick(event, index, col)}
            data-fill-preview={future ? '' : undefined}
            className={cn(
              'relative flex min-w-0 gap-1.5 border-r border-border px-2',
              column.wraps ? 'items-start py-1.5 leading-5' : 'items-center',
              inline && 'items-stretch py-0',
              pinned && 'font-medium',
              column.frozen && 'sticky z-10',
              column.edge && 'shadow-[1px_0_0_var(--color-border)]',
              column.frozen &&
                (selected || open
                  ? 'bg-secondary-soft'
                  : (tint ?? 'bg-surface group-hover/row:bg-subtle')),
              !selected && !open && tintOf(row, prop.id),
              selectedCell && 'bg-secondary-soft/70',
              future &&
                'bg-secondary-soft/50 text-fg-subtle outline -outline-offset-1 outline-secondary/50',
              showHandle && !column.frozen && 'z-[1]',
              isCursor && 'z-[11] shadow-[inset_0_0_0_2px_var(--color-focus)]',
              isCursor && pinned && 'shadow-[inset_0_0_0_2px_var(--color-focus)]',
              prop.type === 'checkbox' && canEdit && 'cursor-pointer',
              !isEditing && 'select-none',
              copied &&
                'after:pointer-events-none after:absolute after:inset-0 after:border-dashed after:border-secondary',
              copied && index === slice.copied?.top && 'after:border-t',
              copied && index === slice.copied?.bottom && 'after:border-b',
              copied && col === slice.copied?.left && 'after:border-l',
              copied && col === slice.copied?.right && 'after:border-r',
            )}
            style={column.frozen ? { left: column.left } : undefined}
          >
            {here.length ? <PeopleHere people={here} first={index === 0} /> : null}
            {pinned && tree ? <TreeToggle row={row} tree={tree} /> : null}
            {pinned && row.icon && !inline ? (
              <span aria-hidden className="shrink-0 text-sm">
                {row.icon}
              </span>
            ) : null}
            {inline ? null : prop.type === 'button' ? (
              <RowButton rowId={row.id} property={prop} enabled={canEdit} />
            ) : (forecast || suggestion) && !isEditing ? (
              <span className="flex min-w-0 items-center gap-1 rounded-xs border border-dashed border-secondary/60 px-1 text-secondary-text">
                <span className="sr-only">{t('automation.previewValue')}</span>
                {suggestedValue == null ? (
                  t('automation.emptyValue')
                ) : (
                  <CellDisplay prop={prop} value={suggestedValue} ctx={cells} />
                )}
              </span>
            ) : prop.type === 'sub_pages' ? (
              <SubpagesCell row={row} value={value} />
            ) : (
              <CellDisplay
                prop={prop}
                value={future ? future.display : isEditing ? editor.snapshot.value : value}
                ctx={cells}
                agent={rowAgent(row, prop)}
                wrap={column.wraps && column.lineLimit === undefined}
                lineLimit={column.lineLimit}
                onOpenRelation={future ? undefined : (target) => openRow(target, 'page')}
                className={pinned && !row.title ? 'text-fg-subtle' : undefined}
              />
            )}
            {pinned && !(future ? future.display : row.title) && !isEditing ? (
              <span className="truncate text-fg-subtle">{t('untitled')}</span>
            ) : null}
            {pinned && !isEditing && !future ? (
              <button
                type="button"
                tabIndex={-1}
                onMouseDown={(event) => event.stopPropagation()}
                onClick={(event) => {
                  event.stopPropagation()
                  api.open(row, event.metaKey || event.ctrlKey ? 'page' : 'peek')
                }}
                className="absolute top-1.5 right-1.5 z-10 hidden h-6 shrink-0 cursor-pointer items-center gap-1 rounded-xs border border-border-strong bg-raised px-1.5 text-xs font-semibold text-fg-muted shadow-control group-hover/row:inline-flex hover:text-fg pointer-coarse:inline-flex"
              >
                <PanelRight aria-hidden className="size-3" />
                {t('rows.open')}
              </button>
            ) : null}
            {isEditing ? (
              <CellEditor
                prop={prop}
                value={editor.snapshot.value}
                initial={editor.initial}
                rowLevel={row.level_rank}
                pageId={row.id}
                tableRow={index}
                tableCol={col}
                savedDraft={editor.snapshot.draft}
                onDraftChange={(draft) => api.store.saveDraft(editor, draft)}
                isDraftMoving={() => api.isDraftMoving(editor)}
                phone={phone}
                onChange={(display, options) => api.commit(editor, display, options)}
                onFilesUploaded={(files) => {
                  const { value } = editor.snapshot
                  api.commit(editor, [...(Array.isArray(value) ? value : []), ...files], {
                    afterClose: true,
                  })
                }}
                onClose={api.closeEditor}
                onRestoreFocus={() => {
                  if (!api.store.get().editing) api.focusGrid()
                }}
              />
            ) : null}
            {showHandle ? (
              <span
                data-fill-handle=""
                title={t('spreadsheet.fillHandle')}
                aria-hidden
                onPointerDown={api.onFillDown}
                onMouseDown={(event) => event.stopPropagation()}
                className="absolute right-0 bottom-0 z-20 hidden size-3 touch-none cursor-crosshair items-center justify-center pointer-fine:flex"
              >
                <span className="pointer-events-none size-2 rounded-xs bg-secondary ring-2 ring-surface" />
              </span>
            ) : null}
          </div>
        )
      })}
      {canEdit ? <div role="presentation" className="border-r border-border" /> : null}
      <div role="presentation" />
    </div>
  )
})

function FillFeedback({ store }: { store: GridStore }) {
  const { t } = useTranslation('databases')
  const fill = useGridState(store, (state) => state.fill)
  if (!fill) return null
  return createPortal(
    <div
      aria-hidden
      className="pointer-events-none fixed z-(--z-float) flex w-max max-w-60 items-center gap-2 rounded-md bg-inverse px-2 py-1 text-xs text-fg-inverse shadow-pop"
      style={{
        left: Math.max(8, Math.min(fill.x + 14, window.innerWidth - 248)),
        top: Math.max(8, fill.y < 50 ? fill.y + 14 : fill.y - 36),
      }}
    >
      {t(fill.series ? 'spreadsheet.continueSeries' : 'spreadsheet.copyValues')}
      <span className="opacity-80">
        {t(fill.copy ? 'spreadsheet.altHeld' : 'spreadsheet.fillKeys')}
      </span>
    </div>,
    document.body,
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
  group,
  order,
  start,
  revealId,
  scroller,
  rowScrollers,
  rowLayout,
  focusRow,
  collapsed,
  onToggle,
  onRows,
  selected,
  results,
  calculating,
  onAdd,
}: {
  api: TableApi
  groupProp: Property
  group: QueryGroup
  order: number
  start: number
  revealId: string | undefined
  scroller: HTMLElement | null
  rowScrollers: RowScrollers
  rowLayout: string
  focusRow: (index: number, groupKey: GroupKey, groupIndex: number) => void
  collapsed: boolean
  onToggle: () => void
  onRows: (key: GroupKey, rows: Row[]) => void
  selected: Set<string>
  /** The calculations over the rows of this group. */
  results: CalculationResult[] | undefined
  calculating: boolean
  onAdd?: () => void
}) {
  const { t } = useTranslation('databases')
  const { key: groupKey, count } = group
  const { database, learnUsers } = useDatabaseContext()
  const { spec, config } = useViewControls()
  const {
    key,
    count: limit,
    ensureVisible,
    showMore,
  } = useRowWindow(database.id, spec, config.row_limit, groupKey)
  const pageSize = config.row_limit ?? GROUP_PAGE
  const { groupRef, query } = useGroupRows<HTMLDivElement>(
    database.id,
    spec,
    groupKey,
    pageSize,
    !collapsed && count > 0,
  )
  const { rows, loaded, total } = usePagedRows(query, limit)
  const revealIndex = revealId ? loaded.findIndex((row) => row.id === revealId) : -1
  useEffect(() => {
    if (!collapsed && revealIndex >= 0 && !query.isPlaceholderData) ensureVisible(revealIndex + 1)
  }, [collapsed, revealIndex, query.isPlaceholderData, ensureVisible])
  useReportRows(
    rows,
    query.isError ? null : { spec, group: groupKey, pageSize },
    order,
    !collapsed && count > 0 && !query.isPlaceholderData,
  )
  useLayoutEffect(() => {
    if (!collapsed && !query.isPlaceholderData) onRows(groupKey, rows)
  }, [collapsed, groupKey, rows, query.isPlaceholderData, onRows])
  useEffect(() => {
    const users = query.data?.pages.flatMap((page) => page.users) ?? []
    if (users.length) learnUsers(users)
  }, [query.data, learnUsers])
  const Chevron = collapsed ? ChevronRight : ChevronDown
  return (
    <div ref={groupRef} role="rowgroup">
      <div role="row" className="sticky left-0 flex h-10 w-fit items-end pb-1">
        <div role="rowheader" className="flex items-center gap-1.5 pl-1">
          <button
            type="button"
            aria-expanded={!collapsed}
            onClick={onToggle}
            className="flex h-7 cursor-pointer items-center gap-1.5 rounded-sm pr-2 pl-1 text-sm font-semibold hover:bg-muted"
          >
            <Chevron aria-hidden className="size-3.5 text-fg-subtle" />
            <GroupLabel prop={groupProp} group={group} />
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
          {count > 0 ? (
            <>
              {query.isPending ? (
                <div className="flex h-9 items-center px-3">
                  <Skeleton className="w-40" />
                </div>
              ) : (
                <TableRows
                  api={api}
                  rows={rows}
                  groupKey={groupKey}
                  start={start}
                  order={order}
                  selected={selected}
                  scroller={scroller}
                  rowScrollers={rowScrollers}
                  rowLayout={rowLayout}
                />
              )}
              {limit === undefined ? (
                <LoadMoreGroupRows
                  query={query}
                  pageSize={pageSize}
                  shown={rows.length}
                  total={count}
                />
              ) : (
                <ShowMoreRows
                  key={key}
                  query={query}
                  shown={rows.length}
                  total={total}
                  count={limit}
                  onShowMore={showMore}
                  focusRow={(index) => focusRow(start + index, groupKey, index)}
                />
              )}
            </>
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
            template={gridTemplate}
            results={results}
            loading={calculating}
          />
        </div>
      ) : null}
    </div>
  )
}
