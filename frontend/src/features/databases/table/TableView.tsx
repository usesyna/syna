import { isApiError, type Schemas } from '@/api/client'
import {
  OpenRowContext,
  RevealRowContext,
  useReportEmptyView,
  useReportRows,
} from '../row/navigation'
import { defaultRangeExtractor, useVirtualizer } from '@tanstack/react-virtual'
import type { Range } from '@tanstack/react-virtual'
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
import { createPortal } from 'react-dom'
import {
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
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { fetchRow, flattenRows, useCalculations, useRows } from '../api'
import { RowButton } from '../automation/RowButton'
import { AutomationPreviewContext } from '../automation/preview'
import { CellDisplay } from '../components/CellDisplay'
import { SubpagesCell } from '../components/SubpagesCell'
import { CellEditor, isInlineType } from '../components/CellEditor'
import type { Direction } from '../components/CellEditor'
import { GroupLabel } from '../components/GroupLabel'
import { TypeIcon } from '../components/look'
import { useAnnounce } from '../components/Announcer'
import { useDatabaseContext } from '../context'
import { valuesForFilter, quickFilter } from '../model/filters'
import { inRange, keyAction, pasteTargets } from '../model/grid'
import {
  cellKey,
  cellSource,
  clipboardCell,
  planPaste,
  readClipboard,
  writeClipboard,
} from '../model/spreadsheet'
import type { CellChange, CellSource, planFill } from '../model/spreadsheet'
import type { CellPos } from '../model/grid'
import { groupResults, usableCalculations } from '../model/calculations'
import type { CalculationResult } from '../model/calculations'
import { columnWrapLimit, isEditable } from '../model/types'
import type { GroupKey, Property, PropertyType, Row, WrapLimit } from '../model/types'
import { defaultColumnWidth } from '../model/layout'
import { cellValue, sameCellValue, writeValueOf } from '../model/values'
import { orderGroups } from '../model/viewState'
import { AddProperty } from '../properties/AddProperty'
import type { PropertySetup } from '../properties/AddProperty'
import { ConvertDialog } from '../properties/ConvertDialog'
import { PropertyDialog } from '../properties/PropertyDialog'
import { PropertyMenu } from '../properties/PropertyMenu'
import { useViewControls } from '../viewContext'
import { useCellDrag } from './cellDrag'
import { offerTime, takeOffer } from '../undoOffer'
import type { EditingCell } from './gridStore'
import { GridStore, parseSlice, useGridState, useRowSlice } from './gridStore'
import { planHistory, remember, replayRevisions } from './history'
import type { HistoryEntry, HistoryStep, RowTransition } from './history'
import { CalculationsRow } from './CalculationsRow'
import { SelectionBar } from './SelectionBar'
import { usePlaceInView } from '../properties/AddProperty'
import { PasteGhostRows, PastePopover } from './PastePreview'
import type { PastePlan } from './PastePreview'
import { useFillDrag } from './useFillDrag'

export const GUTTER = 36
export const ROW_HEIGHT = 36
const ADD_COLUMN = 44
const PAGE_SIZE = 100
const GROUP_PAGE = 50
const CONFIRM_NEW_ROWS = 3
const HISTORY_ROW_BATCH = 500
const CONDITIONAL_TRASH_BATCH = 8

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

function widthOf(prop: Property, widths: Record<string, number>): number {
  return widths[prop.id] ?? defaultColumnWidth(prop.type)
}

/** The table layout: a spreadsheet of the rows, edited in place, read from the keyboard. */
export function TableView({ scroller }: { scroller: HTMLElement | null }) {
  const { t } = useTranslation('databases')
  const context = useDatabaseContext()
  const { database, canEdit, actions, cells, me } = context
  const controls = useViewControls()
  const { config, visible, spec, saved } = controls
  const announce = useAnnounce()
  const { show, dismiss } = useToastHandle()
  const phone = useMediaQuery(PHONE)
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
    flatRows,
    flat.isError ? null : { spec, pageSize: PAGE_SIZE },
    0,
    !grouped && !flat.isPlaceholderData,
  )
  useReportEmptyView(
    grouped &&
      !loading &&
      !groupsQuery.isPlaceholderData &&
      (groupsQuery.isError || groups.every((group) => collapsed.has(group.key))),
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
  const headerRef = useRef<HTMLDivElement>(null)
  const bodyRef = useRef<HTMLDivElement>(null)
  const [selected, setSelected] = useState<Set<string>>(() => new Set())
  const lastSelected = useRef<number | null>(null)
  const undoStack = useRef<HistoryStep[]>([])
  const redoStack = useRef<HistoryStep[]>([])
  const rowWrites = useRef(new Map<string, Promise<void>>())
  // Only contiguous versions acknowledged by our own saves can advance an editor's snapshot.
  const localVersions = useRef(new Map<string, { from: number; to: number }>())
  const pendingEdits = useRef(Promise.resolve())
  const [menuCell, setMenuCell] = useState<CellPos | null>(null)
  const [pendingPaste, setPendingPaste] = useState<PastePlan | null>(null)
  const [pasteReport, setPasteReport] = useState<Pick<PastePlan, 'anchor' | 'issues'> | null>(null)
  const busy = useRef(false)
  const viewSpec = useRef(spec)
  viewSpec.current = spec
  const pressedCell = useRef<CellPos | null>(null)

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
  const editedRowId = useGridState(store, ({ editing }) => editing?.snapshot.row.id)
  const editedIndex = editedRowId ? flatRows.findIndex((row) => row.id === editedRowId) : -1
  const rangeExtractor = useCallback(
    (range: Range) => {
      const indices = defaultRangeExtractor(range)
      // Keep the draft mounted if a sort moves it outside the visible range.
      if (editedIndex >= 0 && !indices.includes(editedIndex)) {
        indices.push(editedIndex)
        indices.sort((a, b) => a - b)
      }
      return indices
    },
    [editedIndex],
  )
  // eslint-disable-next-line react-hooks/incompatible-library -- rows re-render on scroll anyway
  const virtualizer = useVirtualizer<HTMLElement, HTMLDivElement>({
    count: rowCount,
    getScrollElement: () => scroller,
    getItemKey,
    rangeExtractor,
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
  const indexOfRow = useEffectEvent((id: string, index: number) =>
    flatRows[index]?.id === id ? index : flatRows.findIndex((row) => row.id === id),
  )
  useLayoutEffect(() => {
    const body = bodyRef.current
    if (grouped || !body || !scroller) return
    const headerHeight = headerRef.current?.offsetHeight ?? 0
    const viewportTop = scroller.scrollTop + headerHeight
    const first = virtualizer.getVirtualItemForOffset(viewportTop)
    const anchorIndex =
      first &&
      typeof first.key === 'string' &&
      first.start <= viewportTop &&
      viewportTop < first.end
        ? indexOfRow(first.key, first.index)
        : -1

    // Restore the anchor once, after all mounted rows have their new measurements.
    const adjust = virtualizer.shouldAdjustScrollPositionOnItemSizeChange
    virtualizer.shouldAdjustScrollPositionOnItemSizeChange = () => false
    virtualizer.measure()
    // Rebuild the estimates before replacing them with the current DOM heights.
    virtualizer.getTotalSize()
    body
      .querySelectorAll<HTMLDivElement>('[data-index]')
      .forEach((row) => virtualizer.resizeItem(Number(row.dataset.index), row.offsetHeight))
    virtualizer.shouldAdjustScrollPositionOnItemSizeChange = adjust

    if (first && anchorIndex >= 0) {
      // Update the scrollable extent before the browser clamps the restored offset.
      body.style.height = `${virtualizer.getTotalSize()}px`
      const anchor = virtualizer.measurementsCache[anchorIndex]
      if (anchor) {
        const inset = Math.min(viewportTop - first.start, anchor.size - 1)
        virtualizer.scrollToOffset(anchor.start + inset - headerHeight)
      }
    }
  }, [virtualizer, scroller, grouped, rowLayout, controls.view.id])

  useLayoutEffect(() => {
    if (!grouped && scroller && revealIndex >= 0) {
      virtualizer.scrollToIndex(revealIndex, { align: 'auto' })
    }
  }, [grouped, scroller, revealIndex, virtualizer])

  const items = virtualizer.getVirtualItems()
  const lastIndex = (virtualizer.range?.endIndex ?? 0) + virtualizer.options.overscan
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

  useLayoutEffect(() => {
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
    if (cursor.row >= rows.length || cursor.col >= columns.length) {
      store.set({
        cursor:
          rows.length && columns.length
            ? {
                row: Math.min(cursor.row, rows.length - 1),
                col: Math.min(cursor.col, columns.length - 1),
              }
            : null,
        anchor: null,
        editing: null,
      })
    }
  }, [rows, sections, columns, canEdit, focusGrid, scrollToCell, show, store, t])

  const moveTo = useCallback(
    (to: CellPos, extend = false) => {
      const { cursor, anchor } = store.get()
      store.set({ cursor: to, anchor: extend ? (anchor ?? cursor ?? to) : null, editing: null })
      scrollToCell(to)
    },
    [store, scrollToCell],
  )

  const focusedReveal = useRef<string | null>(null)
  useLayoutEffect(() => {
    if (!revealRow?.restoreFocus) {
      focusedReveal.current = null
      return
    }
    if (
      revealIndex < 0 ||
      focusedReveal.current === revealRow.id ||
      !gridRef.current ||
      !columns.length
    )
      return
    const { cursor } = store.get()
    if (cursor && rows[cursor.row]?.id === revealRow.id) scrollToCell(cursor)
    else moveTo({ row: revealIndex, col: Math.min(cursor?.col ?? 0, columns.length - 1) })
    focusGrid()
    focusedReveal.current = revealRow.id
  }, [columns.length, focusGrid, moveTo, revealIndex, revealRow, rows, scrollToCell, store])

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
    async (
      changes: (CellChange & { expectedValue?: unknown })[],
      sources: CellSource[] = [],
      appended: Schemas['SpreadsheetCell'][] = [],
      defaults: Record<string, unknown> = {},
    ) => {
      const cells = changes.map(
        ({ row, prop, display, sources, minimumLevel, expectedValue = cellValue(row, prop) }) => ({
          row_id: row.id,
          property_id: prop.id,
          expected_version: row.version,
          expected_value: expectedValue ?? null,
          minimum_level: minimumLevel ?? row.level_rank,
          value: writeValueOf(prop, display) ?? null,
          sources,
        }),
      )
      const requested = [...cells, ...appended]
      const result = requested.length
        ? await actions.writeCells({ cells: requested, sources, defaults })
        : null
      const skipped = result?.skipped ?? requested.map((_, index) => index)
      const entries: HistoryEntry[] = []
      const revisions = new Map<string, RowTransition>()
      const properties = new Map(changes.map(({ prop }) => [prop.id, prop]))
      for (const { row, previous, previous_values } of result?.updated ?? []) {
        for (const [id, before] of Object.entries(previous_values)) {
          const prop = properties.get(id)!
          entries.push({ row, prop, before, after: cellValue(row, prop) })
        }
        revisions.set(row.id, { before: previous, after: row })
      }
      return {
        failed: requested.length > 0 && !result,
        entries,
        revisions,
        skipped,
        created: result?.created ?? [],
      }
    },
    [actions],
  )

  const advanceLocalVersion = useCallback((row: Row) => {
    const local = localVersions.current.get(row.id)
    return local && row.version >= local.from && row.version < local.to
      ? { ...row, version: local.to }
      : row
  }, [])

  const recordWrite = useCallback(
    (changes: (CellChange & { expectedValue?: unknown })[], editor?: EditingCell) => {
      const at = Date.now()
      const edits = changes.filter(
        ({ row, prop, display, expectedValue = cellValue(row, prop) }) =>
          !sameCellValue(prop, expectedValue, display),
      )
      const ids = [...new Set(edits.map(({ row }) => row.id))]
      const saving = Promise.all(ids.map((id) => rowWrites.current.get(id))).then(async () => {
        const result = await write(
          edits.map((change) => ({ ...change, row: advanceLocalVersion(change.row) })),
        )
        for (const [id, { before, after }] of result.revisions) {
          const previous = localVersions.current.get(id)
          localVersions.current.set(id, {
            from: previous?.to === before.version ? previous.from : before.version,
            to: after.version,
          })
        }
        if (result.skipped.length) {
          if (editor && store.get().editing?.snapshot === editor.snapshot)
            store.set({ editing: null })
          if (!result.failed)
            show({
              title: t('spreadsheet.skipped', { count: result.skipped.length }),
              description: t('spreadsheet.editConflict'),
            })
        }
        return result
      })
      const done = saving.then(() => {
        for (const id of ids) if (rowWrites.current.get(id) === done) rowWrites.current.delete(id)
      })
      for (const id of ids) rowWrites.current.set(id, done)
      // Edits on independent rows can finish out of order, but undo follows input order.
      pendingEdits.current = pendingEdits.current.then(async () => {
        const { entries, revisions } = await saving
        if (entries.length) {
          remember(undoStack.current, { entries, revisions, at })
          redoStack.current = []
        }
      })
    },
    [advanceLocalVersion, write, show, t, store],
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
      if (busy.current || !row || !column || column.prop.type !== 'checkbox' || !canEdit) return
      const next = row.values[column.prop.id] !== true
      recordWrite([{ row, prop: column.prop, display: next }])
      announce(t(next ? 'announce.checked' : 'announce.unchecked', { name: column.prop.name }))
    },
    [recordWrite, canEdit, announce, t],
  )

  const startEdit = useCallback(
    (pos: CellPos, initial?: string) => {
      const column = columnsRef.current[pos.col]
      const row = rowsRef.current[pos.row]
      if (busy.current || !row || !column || !canEdit || !isEditable(column.prop)) return
      const snapshot = { row, prop: column.prop, value: cellValue(row, column.prop) }
      const groupKey = sections.find(
        ({ start, rows }) => pos.row >= start && pos.row < start + rows.length,
      )?.group.key
      store.set({
        cursor: pos,
        anchor: null,
        editing: { ...pos, initial, snapshot, groupKey },
      })
    },
    [store, canEdit, sections],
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
              : ['multi_select', 'person', 'relation', 'files'].includes(prop.type)
                ? []
                : null,
      })),
    )
    if (targets.length) announce(t('announce.cleared', { count: targets.length }))
  }

  const moveCreatedRows = useCallback(
    async (created: Row[], restore: boolean) => {
      const moved: Row[] = []
      const retry: Row[] = []
      const batchSize = restore ? HISTORY_ROW_BATCH : CONDITIONAL_TRASH_BATCH
      for (let offset = 0; offset < created.length; offset += batchSize) {
        const batch = created.slice(offset, offset + batchSize)
        if (restore) {
          const result = await actions.restoreAppendedRows(batch)
          moved.push(...result.restored)
          retry.push(...result.retry)
        } else {
          const result = await actions.undoAppendedRows(batch)
          moved.push(...result.trashed)
          retry.push(...result.retry)
        }
      }
      if (created.length > moved.length) {
        show({
          title: t('spreadsheet.historyRowsSkipped', { count: created.length - moved.length }),
        })
      }
      return { moved, retry }
    },
    [actions, show, t],
  )

  const replayHistory = useCallback(
    async (direction: 'undo' | 'redo', target?: HistoryStep) => {
      if (busy.current) return
      busy.current = true
      try {
        await pendingEdits.current
        const reverting = direction === 'undo'
        const stack = reverting ? undoStack.current : redoStack.current
        const last = stack.at(-1)
        if (target && target !== last) return
        // The latest action wins: a trash or a deletion with its toast still there, or the last edit.
        const offered = reverting && !target ? offerTime(database.id) : null
        if (offered !== null && (!last || offered > last.at)) {
          takeOffer(database.id)
          return
        }
        const step = last
        if (!step) return
        const ids = [...new Set(step.entries.map(({ row }) => row.id))]
        const reads = await Promise.allSettled(ids.map(fetchRow))
        const retryRows = new Set<string>()
        const currentRows = new Map<string, Row>()
        reads.forEach((read, index) => {
          const id = ids[index]!
          if (read.status === 'fulfilled') currentRows.set(id, read.value)
          else if (!isApiError(read.reason, 404)) retryRows.add(id)
        })
        const changes = planHistory(step, currentRows, direction)
        const [{ entries, revisions, failed }, { moved: created, retry: retryCreated }] =
          await Promise.all([write(changes), moveCreatedRows(step.created ?? [], !reverting)])
        const retryCells = new Set(failed ? changes.map(({ row, prop }) => cellKey(row, prop)) : [])
        const retryEntries = step.entries.filter(
          ({ row, prop }) => retryRows.has(row.id) || retryCells.has(cellKey(row, prop)),
        )
        const skipped = step.entries.length - entries.length - retryEntries.length
        const confirmed = replayRevisions(stack.slice(0, -1), step, entries, revisions, direction)
        if (retryEntries.length || retryCreated.length) {
          step.entries = retryEntries
          step.created = retryCreated
          show({ title: t('spreadsheet.historyRetry'), tone: 'error' })
        } else {
          stack.pop()
          if (step.toast !== undefined) dismiss(step.toast)
        }
        if (entries.length || created.length) {
          remember(reverting ? redoStack.current : undoStack.current, {
            entries: reverting
              ? entries.map((entry) => ({ ...entry, before: entry.after, after: entry.before }))
              : entries,
            created,
            revisions: confirmed,
            at: Date.now(),
          })
        }
        if (skipped) {
          announce(
            t(reverting ? 'announce.undoSkipped' : 'announce.redoSkipped', { count: skipped }),
          )
        } else if (entries.length || created.length) {
          announce(t(reverting ? 'announce.undone' : 'announce.redone'))
        }
      } finally {
        busy.current = false
      }
    },
    [database.id, dismiss, moveCreatedRows, write, announce, show, t],
  )

  const applyFill = useCallback(
    async ({ changes, conflicts, skipped, inputs }: ReturnType<typeof planFill>) => {
      if (busy.current || (!changes.length && !skipped)) return
      busy.current = true
      try {
        await pendingEdits.current
        const { entries, skipped: failed, revisions } = await write(changes, inputs)
        const history: HistoryStep | undefined = entries.length
          ? { entries, revisions, at: Date.now() }
          : undefined
        if (history) {
          remember(undoStack.current, history)
          redoStack.current = []
        }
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
            : history
              ? {
                  label: t('undo'),
                  onClick: () => {
                    focusGrid()
                    void replayHistory('undo', history)
                  },
                }
              : undefined,
        })
        if (history) history.toast = toast
      } finally {
        busy.current = false
      }
    },
    [write, focusGrid, replayHistory, show, t],
  )
  const fill = useFillDrag(store, gridRef, scroller, applyFill)
  const onFillDown = useCallback(
    (event: PointerEvent) => {
      if (!busy.current) {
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
    [fill, cells],
  )

  const api = useMemo<TableApi>(
    () => ({
      store,
      columns,
      template,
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
      template,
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
    if (canEdit && (event.metaKey || event.ctrlKey) && !event.altKey) {
      const key = event.key.toLowerCase()
      if (key === 'z' || (key === 'y' && !event.shiftKey)) {
        event.preventDefault()
        void replayHistory(key === 'y' || event.shiftKey ? 'redo' : 'undo')
        return
      }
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
    if (busy.current && ['clear', 'addRow'].includes(action.kind)) {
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
        void replayHistory('undo')
        break
      case 'redo':
        event.preventDefault()
        void replayHistory('redo')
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
    // The first click opens an editor. Selecting or editing text gives it the shortcuts.
    if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement)
      return target.selectionStart === target.selectionEnd
    return true
  }

  function onEditorKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (
      !canEdit ||
      event.defaultPrevented ||
      event.nativeEvent.isComposing ||
      !(event.metaKey || event.ctrlKey) ||
      event.altKey ||
      event.shiftKey ||
      event.key.toLowerCase() !== 'z' ||
      !isUntouchedEditor(event.target) ||
      offerTime(database.id) === null
    )
      return
    event.preventDefault()
    event.stopPropagation()
    closeEditor()
    void replayHistory('undo')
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
    if (busy.current) return
    setPendingPaste(null)
    focusGrid()
    busy.current = true
    try {
      await pendingEdits.current
      const existing = plan.accepted.filter((cell) => plan.rows[cell.row])
      const appended = append ? plan.accepted.filter((cell) => !plan.rows[cell.row]) : []
      const { entries, revisions, created, skipped } = await write(
        existing.map(({ row, prop, value, sources }) => ({
          row: advanceLocalVersion(plan.rows[row]!),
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
      const history: HistoryStep = { entries, created, revisions, at: Date.now() }
      if (entries.length || created.length) {
        remember(undoStack.current, history)
        redoStack.current = []
      }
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
                void replayHistory('undo', history)
              },
            }
          : undefined
      history.toast = show({ title, description: summary || undefined, action })
    } finally {
      busy.current = false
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
      busy.current ||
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
    let destination = rowsRef.current
    const defaults = valuesForFilter(config.filter, database.properties, me.id)
    if (grouped && end > destination.length && groupProp) {
      const expanded = sections.filter((section) => !collapsed.has(section.group.key))
      const lastGroup = expanded.at(-1)
      if (lastGroup && expanded.every((section) => section.rows.length >= section.group.count)) {
        const key = lastGroup.group.key
        defaults[groupProp.id] =
          key === null || !['person', 'multi_select'].includes(groupProp.type) ? key : [key]
      } else {
        end = destination.length
        show({ title: t('spreadsheet.loadGroupRows') })
      }
    }
    if (!grouped && end > destination.length && flat.hasNextPage) {
      busy.current = true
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
        busy.current = false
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
    const onUp = async () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      document.body.style.cursor = ''
      if (width !== startWidth && canEdit) {
        await actions.updateView(controls.view.id, {
          set_property_width: { property_id: prop.id, width },
        })
      }
      setLiveWidths((current) => {
        if (current[prop.id] !== width) return current
        const next = { ...current }
        delete next[prop.id]
        return next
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
  const allSelected = rows.length > 0 && selectedRows.length === rows.length
  const gridStyle = { '--cols': template, width: contentWidth + 'px' } as CSSProperties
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
            aria-rowcount={total + 1}
            aria-colcount={columns.length}
            aria-multiselectable
            aria-busy={loading || undefined}
            data-database-grid=""
            onKeyDown={onKeyDown}
            onKeyDownCapture={onEditorKeyDown}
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
            style={{ minWidth: '100%', width: `max(100%, ${contentWidth}px)` }}
          >
            {/* Column headers */}
            <div ref={headerRef} role="rowgroup" className="sticky top-0 z-30">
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
              <TableSkeleton template={template} columns={columns.length} />
            ) : grouped && groupProp ? (
              <div ref={bodyRef} role="presentation">
                {sections.map((section, order) => (
                  <GroupSection
                    key={String(section.group.key)}
                    api={api}
                    groupProp={groupProp}
                    groupKey={section.group.key}
                    count={section.group.count}
                    order={order}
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
                className="relative [overflow-anchor:none]"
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

            {pendingPaste ? (
              <PasteGhostRows
                plan={pendingPaste}
                template={template}
                width={contentWidth}
                cells={cells}
              />
            ) : null}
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
  groupKey,
  selected,
  top,
  width,
  measureRow,
}: {
  api: TableApi
  row: Row
  index: number
  groupKey?: GroupKey
  selected: boolean
  /** Offset of a virtual row; rows of groups flow in place. */
  top?: number
  width: number
  measureRow?: (row: HTMLDivElement | null) => void
}) {
  const { t } = useTranslation('databases')
  const { database, cells, openRow } = useDatabaseContext()
  const open = useContext(OpenRowContext) === row.id
  const simulated = useContext(AutomationPreviewContext).get(row.id)
  const slice = parseSlice(useRowSlice(api.store, index))
  const { columns, template, canEdit, phone } = api
  const preview = useGridState(api.store, (state) => state.fill?.preview.get(index))
  const editor = useGridState(api.store, ({ editing }) =>
    editing?.snapshot.row.id === row.id && editing.groupKey === groupKey ? editing : null,
  )
  const editingInline = Boolean(!phone && editor && isInlineType(editor.snapshot.prop))
  return (
    <div
      ref={measureRow}
      role="row"
      aria-rowindex={index + 2}
      aria-selected={selected || undefined}
      data-row-id={row.id}
      data-database-row-id={row.id}
      data-row-open={open || undefined}
      data-automation-preview={simulated ? '' : undefined}
      data-index={measureRow ? index : undefined}
      className={cn(
        'group/row grid border-b border-border bg-surface transition-colors duration-(--duration-fast)',
        api.variableHeight || editingInline ? 'min-h-9' : 'h-9',
        selected || open || simulated ? 'bg-secondary-soft' : 'hover:bg-subtle',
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
        return (
          <div
            key={prop.id}
            id={cellId(database.id, index, col)}
            role="gridcell"
            aria-colindex={col + 1}
            aria-selected={isCursor || selectedCell || undefined}
            aria-readonly={!canEdit || !isEditable(prop) || undefined}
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
              pinned && 'sticky z-10 font-medium shadow-[1px_0_0_var(--color-border)]',
              pinned &&
                (selected || open ? 'bg-secondary-soft' : 'bg-surface group-hover/row:bg-subtle'),
              selectedCell && 'bg-secondary-soft/70',
              future &&
                'bg-secondary-soft/50 text-fg-subtle outline -outline-offset-1 outline-secondary/50',
              showHandle && !pinned && 'z-[1]',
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
            style={pinned ? { left: GUTTER } : undefined}
          >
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
  order,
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
  order: number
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
  useReportRows(
    rows,
    query.isError ? null : { spec, group: groupKey, pageSize: GROUP_PAGE },
    order,
    !collapsed && !query.isPlaceholderData,
  )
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
              groupKey={groupKey}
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
