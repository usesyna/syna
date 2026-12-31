import { useReportEmptyView, useReportRows } from '../row/navigation'
import { useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronLeft, ChevronRight, Ellipsis, EyeOff, Plus } from 'lucide-react'
import {
  createContext,
  memo,
  use,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import type { KeyboardEvent, PointerEvent as ReactPointerEvent, ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { Button, IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { EmptyState } from '@/components/ui/EmptyState'
import { Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { flattenRows, relocateRow, useRows } from '../api'
import { useAnnounce } from '../components/Announcer'
import { GroupLabel, groupName } from '../components/GroupLabel'
import { RowCard } from '../components/RowCard'
import { useCanAddRows, useCanEditView, useDatabaseContext } from '../context'
import { ListView } from '../list/ListView'
import { BOARD_COLUMN_WIDTHS } from '../model/layout'
import { datesByOf, groupValue, newRowInGroup } from '../model/groups'
import { GROUPABLE_TYPES } from '../model/types'
import type { GroupKey, Property, QueryGroup, Row } from '../model/types'
import { orderGroups } from '../model/viewState'
import { moveOf, refusalText, rulesOf } from '../model/statusRules'
import { movesQuery, useMoves, useRuleNames, useStarts } from '../moves'
import { useNewRow } from '../useNewRow'
import { BoardCalculationButton, BoardCalculationLine } from './BoardCalculation'
import { RetryRows } from '../components/RowPaging'
import { useViewControls, ViewControlsContext } from '../viewContext'

const PAGE = 50
const DRAG_THRESHOLD = 4
const EDGE = 64

interface DropTarget {
  key: GroupKey
  /** Position among the cards of the column, the moved card left out. */
  index: number
  /** The lane it is in, when that is not the one the card comes from. */
  lane?: { key: GroupKey }
}

interface LaneState {
  prop: Property
  group: QueryGroup
  groups: QueryGroup[]
  /** A card of another lane held over this one. */
  visiting: Dragging | null
  /** Tells the other lanes that a card of this one is held over them. */
  visit: (dragging: Dragging | null) => void
}

const LaneContext = createContext<LaneState | null>(null)
// The key of no column: a card held over another lane has no target in its own.
const ELSEWHERE = '\0elsewhere'
const keyOf = (value: string | undefined): GroupKey => (value === 'null' ? null : (value ?? null))

interface Dragging {
  row: Row
  fromKey: GroupKey
  target: DropTarget
  /** Pointer drags float a copy of the card; keyboard moves only show the target. */
  pointer: boolean
}

/** The board layout, whole or split into lanes by a second property. */
export function BoardView({ scroller = null }: { scroller?: HTMLElement | null }) {
  const { database } = useDatabaseContext()
  const { config } = useViewControls()
  const usable = (id: string | null) =>
    database.properties.find((prop) => prop.id === id && GROUPABLE_TYPES.has(prop.type))
  const laneProp = usable(config.subgroup_by)
  return laneProp && laneProp.id !== config.group_by && usable(config.group_by) ? (
    <Lanes prop={laneProp} />
  ) : (
    <Board scroller={scroller} />
  )
}

// Columns report their rows in display order: each lane starts well after the one before.
const LANE_ORDER = 10_000

function Lanes({ prop }: { prop: Property }) {
  const { t } = useTranslation('databases')
  const { database, cells } = useDatabaseContext()
  const controls = useViewControls()
  const { spec, config } = controls
  const datesBy = datesByOf(prop, config)
  const lanesSpec = useMemo(
    () => ({ ...spec, group_by: prop.id, group_dates_by: datesBy }),
    [spec, prop.id, datesBy],
  )
  const lanes = useRows(database.id, lanesSpec, { pageSize: 1 })
  const [closed, setClosed] = useState<Set<GroupKey>>(() => new Set())
  const [visitor, setVisitor] = useState<Dragging | null>(null)
  const groups = (lanes.data?.pages[0]?.groups ?? []).filter((group) => group.count > 0)
  // One spec a lane, the same object until the lanes or the view change: the columns fetch and
  // report their rows by it.
  const keys = JSON.stringify((lanes.data?.pages[0]?.groups ?? []).map((group) => group.key))
  const specs = useMemo(
    () =>
      new Map(
        (JSON.parse(keys) as GroupKey[]).map((key) => [
          key,
          {
            ...spec,
            within: { property: prop.id, key, ...(datesBy ? { dates_by: datesBy } : {}) },
          },
        ]),
      ),
    [keys, spec, prop.id, datesBy],
  )
  const scoped = useMemo(
    () => new Map(Array.from(specs, ([key, within]) => [key, { ...controls, spec: within }])),
    [specs, controls],
  )
  if (lanes.isPending) return <Skeleton className="m-4 h-24" />
  if (!groups.length) return lanes.isError ? <RetryRows query={lanes} /> : <Board />
  return (
    <div className="grid gap-2">
      {groups.map((group, index) => {
        const open = !closed.has(group.key)
        const Chevron = open ? ChevronDown : ChevronRight
        return (
          <section
            key={String(group.key)}
            data-board-lane={String(group.key)}
            aria-label={t('board.lane', {
              name: groupName(prop, group, cells, t, config.group_dates_by),
            })}
          >
            <button
              type="button"
              aria-expanded={open}
              onClick={() =>
                setClosed((current) => {
                  const next = new Set(current)
                  if (!next.delete(group.key)) next.add(group.key)
                  return next
                })
              }
              className="sticky left-0 mx-4 flex h-8 cursor-pointer items-center gap-1.5 rounded-sm pr-2 pl-1 text-sm font-semibold hover:bg-muted sm:mx-0"
            >
              <Chevron aria-hidden className="size-3.5 text-fg-subtle" />
              <GroupLabel prop={prop} group={group} />
              <span className="text-xs font-medium text-fg-subtle tabular-nums">{group.count}</span>
            </button>
            {open ? (
              <ViewControlsContext.Provider value={scoped.get(group.key)!}>
                <LaneContext.Provider
                  value={{
                    prop,
                    group,
                    groups,
                    visiting: visitor?.target.lane?.key === group.key ? visitor : null,
                    visit: setVisitor,
                  }}
                >
                  <NearScreen>
                    <Board orderFrom={(index + 1) * LANE_ORDER} />
                  </NearScreen>
                </LaneContext.Provider>
              </ViewControlsContext.Provider>
            ) : null}
          </section>
        )
      })}
    </div>
  )
}

/** Shows its content once it comes near the screen, and keeps it from then on. */
function NearScreen({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null)
  const [near, setNear] = useState(() => typeof IntersectionObserver === 'undefined')
  useEffect(() => {
    if (near || !ref.current) return
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry?.isIntersecting) setNear(true)
      },
      { rootMargin: '400px 0px' },
    )
    observer.observe(ref.current)
    return () => observer.disconnect()
  }, [near])
  return near ? children : <div ref={ref} className="h-64" />
}

function laneElement(key: GroupKey) {
  return document.querySelector(`[data-board-lane="${String(key)}"]`)
}

/** A column per group, with cards moved between them. */
function Board({
  scroller = null,
  orderFrom = 0,
}: {
  scroller?: HTMLElement | null
  orderFrom?: number
}) {
  const { t } = useTranslation('databases')
  const { database, canEdit: canEditRows, actions, cells, openRow } = useDatabaseContext()
  const canEditView = useCanEditView()
  const controls = useViewControls()
  const { config, spec, saved } = controls
  const queryClient = useQueryClient()
  const announce = useAnnounce()
  const notify = useToast()
  const groupProp = database.properties.find((prop) => prop.id === config.group_by)
  // A card moves by changing its group, which a synced column does not allow.
  const canEdit = canEditRows && !groupProp?.synced
  const usable = groupProp && GROUPABLE_TYPES.has(groupProp.type)
  const canArrangeGroups =
    canEditView && (groupProp?.type !== 'relation' || config.group_by === saved.group_by)
  const groupsQuery = useRows(database.id, spec, { pageSize: 1, enabled: Boolean(usable) })
  const groups = useMemo(
    () => orderGroups(groupsQuery.data?.pages[0]?.groups ?? [], config),
    [groupsQuery.data, config],
  )
  const shown = groups.filter((group) => !group.hidden)
  useReportEmptyView(
    !usable ||
      (!groupsQuery.isPending &&
        !groupsQuery.isPlaceholderData &&
        (groupsQuery.isError || !shown.length)),
  )
  const hidden = groups.filter((group) => group.hidden)
  const width = BOARD_COLUMN_WIDTHS[config.card_size] ?? BOARD_COLUMN_WIDTHS.medium
  const sorted = spec.sorts.length > 0
  const boardRef = useRef<HTMLDivElement>(null)
  const lane = use(LaneContext)
  const visitLane = lane?.visit
  const laneKey = lane?.group.key
  const visiting = lane?.visiting
  const [dragging, setDragging] = useState<Dragging | null>(null)
  const draggingRef = useRef<Dragging | null>(null)
  useLayoutEffect(() => {
    draggingRef.current = dragging
  }, [dragging])
  const overlayRef = useRef<HTMLDivElement>(null)
  const properties = useMemo(
    () => controls.visible.filter((prop) => prop.id !== config.group_by),
    [controls.visible, config.group_by],
  )

  const held = useMemo<Dragging | null>(() => {
    if (dragging?.target.lane) return { ...dragging, target: { key: ELSEWHERE, index: -1 } }
    return dragging ?? (visiting ? { ...visiting, fromKey: ELSEWHERE } : null)
  }, [dragging, visiting])
  const refusals = useRefusals(held?.row, groupProp, groups, visiting ? lane : null)
  const refusalNow = useMoveCheck(groupProp, lane?.prop)

  const nameOf = useCallback(
    (key: GroupKey) => {
      const group = groups.find((item) => item.key === key)
      return groupProp && group ? groupName(groupProp, group, cells, t, config.group_dates_by) : ''
    },
    [groupProp, groups, cells, t, config.group_dates_by],
  )

  /** The cards of a column as the DOM shows them, the moved one left out. */
  const cardsOf = useCallback((key: GroupKey, except?: string, within?: Element | null) => {
    const column = (within ?? boardRef.current)?.querySelector<HTMLElement>(
      `[data-board-column="${String(key)}"]`,
    )
    return Array.from(column?.querySelectorAll<HTMLElement>('[data-card-id]') ?? []).filter(
      (card) => card.dataset.cardId !== except,
    )
  }, [])

  const place = useCallback(
    (state: Dragging) => {
      if (!groupProp) return
      const { row, fromKey, target } = state
      const destination = groups.find((item) => item.key === target.key)
      if (!destination) return
      const other = target.lane && lane?.groups.find((item) => item.key === target.lane!.key)
      if (target.lane && !other) return
      const cards = cardsOf(target.key, row.id, target.lane && laneElement(target.lane.key))
      const beforeId = cards[target.index]?.dataset.cardId ?? null
      const afterId = target.index > 0 ? (cards[target.index - 1]?.dataset.cardId ?? null) : null
      if (lane && other) {
        const at = actions.currentCellValue(row, lane.prop)
        const next = groupValue(lane.prop, at, lane.group.key, other)
        const current = actions.currentCellValue(row, groupProp)
        const value =
          fromKey === target.key ? current : groupValue(groupProp, current, fromKey, destination)
        if (next === undefined || value === undefined) return
        void actions.editCells(
          [
            { row, prop: lane.prop, display: next },
            ...(fromKey === target.key ? [] : [{ row, prop: groupProp, display: value }]),
          ],
          {
            placement: sorted
              ? undefined
              : { row_id: row.id, before_id: beforeId, after_id: afterId },
          },
        )
        announce(
          t('board.droppedLane', {
            title: row.title || t('untitled'),
            group: nameOf(target.key),
            lane: groupName(lane.prop, other, cells, t, config.group_dates_by),
          }),
        )
        return
      }
      const sameSpot =
        fromKey === target.key &&
        cardsOf(fromKey).findIndex((card) => card.dataset.cardId === row.id) === target.index
      if (sameSpot) return
      const current = actions.currentCellValue(row, groupProp)
      const value =
        fromKey === target.key ? current : groupValue(groupProp, current, fromKey, destination)
      if (value === undefined) return
      if (fromKey !== target.key || !sorted) {
        const saving = actions.editCell(
          row,
          groupProp,
          value,
          sorted ? undefined : { before_id: beforeId, after_id: afterId },
        )
        const previous = { ...row, values: { ...row.values, [groupProp.id]: current } }
        const refreshInactive = relocateRow(
          queryClient,
          database.id,
          previous,
          groupProp.id,
          target.key,
          beforeId,
          spec,
        )
        void saving.then(({ skipped }) => {
          if (skipped.length) return refreshInactive()
        })
      }
      const title = row.title || t('untitled')
      announce(
        groupProp.type === 'relation' && target.key === null && Array.isArray(value) && value.length
          ? t('board.removedFrom', { title, group: nameOf(fromKey) })
          : t('board.dropped', { title, group: nameOf(target.key), position: target.index + 1 }),
      )
    },
    [
      groupProp,
      groups,
      cardsOf,
      queryClient,
      database.id,
      actions,
      sorted,
      spec,
      announce,
      t,
      nameOf,
      lane,
      cells,
      config.group_dates_by,
    ],
  )

  /** A status with rules takes the card only where a move leads: otherwise it stays, and the
   * person hears why. */
  const drop = useCallback(
    (state: Dragging) => {
      const { row, fromKey, target } = state
      const changes: [Property, GroupKey][] = []
      if (groupProp && fromKey !== target.key) changes.push([groupProp, target.key])
      if (lane && target.lane) changes.push([lane.prop, target.lane.key])
      if (!changes.some(([prop]) => rulesOf(prop).length)) return place(state)
      void refusalNow(row, changes).then((reason) => {
        if (reason === null) return place(state)
        const title = t('moves.stays', {
          title: row.title || t('untitled'),
          group: nameOf(target.key),
        })
        notify({ tone: 'error', title, description: reason })
        announce(`${title}. ${reason}`)
      })
    },
    [groupProp, lane, place, refusalNow, notify, announce, nameOf, t],
  )

  // --- Pointer dragging ---------------------------------------------------------

  const targetAt = useCallback(
    (x: number, y: number, rowId: string): DropTarget | null => {
      const over =
        laneKey === undefined
          ? null
          : (document
              .elementsFromPoint(x, y)
              .map((element) => element.closest<HTMLElement>('[data-board-lane]'))
              .find(Boolean) ?? null)
      const overKey = keyOf(over?.dataset.boardLane)
      const visited = over && overKey !== laneKey ? over : null
      const columns = Array.from(
        (visited ?? boardRef.current)?.querySelectorAll<HTMLElement>('[data-board-column]') ?? [],
      )
      for (const column of columns) {
        const box = column.getBoundingClientRect()
        if (x < box.left || x > box.right) continue
        const key = keyOf(column.dataset.boardColumn)
        const cards = cardsOf(key, rowId, visited)
        let index = cards.length
        for (let i = 0; i < cards.length; i += 1) {
          const rect = cards[i]!.getBoundingClientRect()
          if (y < rect.top + rect.height / 2) {
            index = i
            break
          }
        }
        return visited ? { key, index, lane: { key: overKey } } : { key, index }
      }
      return null
    },
    [cardsOf, laneKey],
  )

  const startPointer = useCallback(
    (event: ReactPointerEvent<HTMLElement>, row: Row, fromKey: GroupKey) => {
      if (!canEdit || event.button !== 0 || (event.target as HTMLElement).closest('a,button,input'))
        return
      const card = event.currentTarget
      const box = card.getBoundingClientRect()
      const start = { x: event.clientX, y: event.clientY }
      const offset = { x: event.clientX - box.left, y: event.clientY - box.top }
      let active = false
      let last = { x: event.clientX, y: event.clientY }
      let frame = 0

      const follow = () => {
        const overlay = overlayRef.current
        if (overlay)
          overlay.style.transform = `translate3d(${last.x - offset.x}px, ${last.y - offset.y}px, 0) rotate(1.5deg)`
      }
      const scroll = () => {
        const board = boardRef.current
        if (!board || !active) return
        const rect = board.getBoundingClientRect()
        const speed = last.x < rect.left + EDGE ? -1 : last.x > rect.right - EDGE ? 1 : 0
        if (speed) board.scrollLeft += speed * 14
        frame = requestAnimationFrame(scroll)
      }
      const onMove = (move: PointerEvent) => {
        last = { x: move.clientX, y: move.clientY }
        if (!active) {
          if (Math.hypot(move.clientX - start.x, move.clientY - start.y) < DRAG_THRESHOLD) return
          active = true
          document.body.style.userSelect = 'none'
          const first = { row, fromKey, target: { key: fromKey, index: 0 }, pointer: true }
          draggingRef.current = first
          setDragging(first)
          frame = requestAnimationFrame(scroll)
        }
        follow()
        const target = targetAt(move.clientX, move.clientY, row.id)
        const current = draggingRef.current
        if (
          target &&
          current &&
          (target.key !== current.target.key ||
            target.index !== current.target.index ||
            target.lane?.key !== current.target.lane?.key)
        ) {
          const next = { ...current, target }
          draggingRef.current = next
          setDragging(next)
          visitLane?.(next.target.lane ? next : null)
        }
      }
      const finish = (commit: boolean) => {
        window.removeEventListener('pointermove', onMove)
        window.removeEventListener('pointerup', onUp)
        window.removeEventListener('keydown', onKey, true)
        cancelAnimationFrame(frame)
        document.body.style.userSelect = ''
        const state = draggingRef.current
        draggingRef.current = null
        setDragging(null)
        visitLane?.(null)
        if (commit && state) drop(state)
      }
      const onUp = () => {
        if (!active) {
          finish(false)
          return
        }
        finish(true)
      }
      const onKey = (key: globalThis.KeyboardEvent) => {
        if (key.key === 'Escape' && active) {
          key.preventDefault()
          key.stopPropagation()
          finish(false)
          announce(t('board.cancelled'))
        }
      }
      window.addEventListener('pointermove', onMove)
      window.addEventListener('pointerup', onUp)
      window.addEventListener('keydown', onKey, true)
      requestAnimationFrame(follow)
    },
    [canEdit, targetAt, drop, announce, t, visitLane],
  )

  useEffect(() => {
    if (dragging?.pointer && overlayRef.current) overlayRef.current.style.width = `${width}px`
  }, [dragging, width])

  // --- Keyboard -------------------------------------------------------------------

  const columnKeys = shown.map((group) => group.key)

  function focusCard(key: GroupKey, index: number) {
    const cards = cardsOf(key)
    const card = cards[Math.max(0, Math.min(cards.length - 1, index))]
    card?.focus()
  }

  function onCardKey(event: KeyboardEvent<HTMLElement>, row: Row, key: GroupKey) {
    const cards = cardsOf(key)
    const index = cards.findIndex((card) => card.dataset.cardId === row.id)
    const column = columnKeys.indexOf(key)
    const current = draggingRef.current
    if (current && !current.pointer) {
      event.preventDefault()
      const { target } = current
      const targetColumn = columnKeys.indexOf(target.key)
      let next: DropTarget
      if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        const step = event.key === 'ArrowLeft' ? -1 : 1
        const nextKey =
          columnKeys[Math.max(0, Math.min(columnKeys.length - 1, targetColumn + step))]!
        const size = cardsOf(nextKey, row.id).length
        next = { key: nextKey, index: Math.min(target.index, size) }
      } else if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
        const size = cardsOf(target.key, row.id).length
        next = {
          key: target.key,
          index: Math.max(0, Math.min(size, target.index + (event.key === 'ArrowUp' ? -1 : 1))),
        }
      } else if (event.key === ' ' || event.key === 'Enter') {
        setDragging(null)
        drop(current)
        requestAnimationFrame(() =>
          boardRef.current?.querySelector<HTMLElement>(`[data-card-id="${row.id}"]`)?.focus(),
        )
        return
      } else if (event.key === 'Escape') {
        setDragging(null)
        announce(t('board.cancelled'))
        return
      } else {
        return
      }
      setDragging({ ...current, target: next })
      const over = t('board.over', {
        group: nameOf(next.key),
        position: next.index + 1,
        count: cardsOf(next.key, row.id).length + 1,
      })
      const refusal = next.key === current.fromKey ? undefined : refusals.get(next.key)
      announce(refusal ? `${over}. ${t('moves.notNow')} ${refusal}` : over)
      return
    }
    switch (event.key) {
      case 'ArrowDown':
      case 'ArrowUp':
        event.preventDefault()
        focusCard(key, index + (event.key === 'ArrowDown' ? 1 : -1))
        break
      case 'ArrowLeft':
      case 'ArrowRight': {
        event.preventDefault()
        const nextKey = columnKeys[column + (event.key === 'ArrowLeft' ? -1 : 1)]
        if (nextKey !== undefined) focusCard(nextKey, index)
        break
      }
      case ' ':
        if (!canEdit) break
        event.preventDefault()
        setDragging({ row, fromKey: key, target: { key, index }, pointer: false })
        announce(t('board.lifted', { title: row.title || t('untitled') }))
        break
      case 'Enter':
        event.preventDefault()
        openRow(row)
        break
      default:
        break
    }
  }

  // --- Group order and visibility ------------------------------------------------

  function moveGroup(key: GroupKey, step: -1 | 1) {
    const order = groups.map((group) => group.key)
    const index = order.indexOf(key)
    const target = index + step
    if (target < 0 || target >= order.length) return
    const next = [...order]
    next.splice(index, 1)
    next.splice(target, 0, key)
    controls.saveConfig({ group_order: next })
  }

  function setHidden(key: GroupKey, hide: boolean) {
    const current = saved.hidden_groups
    controls.saveConfig({
      hidden_groups: hide
        ? [...current.filter((item) => item !== key), key]
        : current.filter((item) => item !== key),
    })
  }

  if (!usable)
    return (
      <>
        <BoardSetup />
        <ListView scroller={scroller} />
      </>
    )

  return (
    <div
      ref={boardRef}
      role="region"
      aria-label={t('board.label', { name: groupProp.name })}
      aria-roledescription={t('board.role')}
      className="flex snap-x snap-mandatory items-start gap-3 overflow-x-auto overscroll-x-contain px-4 pt-2 pb-6 sm:snap-none sm:px-0"
    >
      {groupsQuery.isPending
        ? Array.from({ length: 3 }, (_, index) => (
            <div key={index} className="grid shrink-0 gap-2 p-2" style={{ width }}>
              <Skeleton className="w-24" />
              <Skeleton className="h-16 w-full rounded-md" />
              <Skeleton className="h-16 w-full rounded-md" />
            </div>
          ))
        : shown.map((group, index) => (
            <BoardColumn
              key={String(group.key)}
              group={group}
              emptyAt={
                group.count || groupsQuery.isPlaceholderData ? undefined : groupsQuery.dataUpdatedAt
              }
              order={orderFrom + index}
              groupProp={groupProp}
              width={width}
              properties={properties}
              dragging={held}
              refusal={held && held.fromKey !== group.key ? refusals.get(group.key) : undefined}
              canArrangeGroups={canArrangeGroups}
              first={index === 0}
              last={index === shown.length - 1}
              onPointerDown={startPointer}
              onCardKey={onCardKey}
              onMove={(step) => moveGroup(group.key, step)}
              onHide={() => setHidden(group.key, true)}
            />
          ))}
      {!groupsQuery.isPending && !shown.length ? (
        <p className="py-6 text-sm text-fg-subtle">
          {spec.filter || spec.narrow?.length || spec.search
            ? t('empty.filtered')
            : t('empty.cards')}
        </p>
      ) : null}
      {hidden.length ? (
        <section
          aria-label={t('board.hiddenGroups')}
          className="w-56 shrink-0 snap-start rounded-lg p-2"
        >
          <h3 className="mb-2 px-1 text-xs font-semibold text-fg-subtle">
            {t('board.hiddenGroups')}
          </h3>
          <ul className="grid gap-1">
            {hidden.map((group) => (
              <li
                key={String(group.key)}
                className="flex h-8 items-center gap-2 rounded-sm px-1 text-sm hover:bg-subtle"
              >
                <GroupLabel prop={groupProp} group={group} />
                <span className="text-xs text-fg-subtle tabular-nums">{group.count}</span>
                {canArrangeGroups ? (
                  <Button
                    size="xs"
                    variant="ghost"
                    className="ml-auto"
                    onClick={() => setHidden(group.key, false)}
                  >
                    {t('board.show')}
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {dragging?.pointer
        ? createPortal(
            <div
              ref={overlayRef}
              aria-hidden
              className="pointer-events-none fixed top-0 left-0 z-50 will-change-transform"
              style={{ width }}
            >
              <RowCard
                row={dragging.row}
                properties={properties}
                className="border-border-strong shadow-dialog"
              />
            </div>,
            document.body,
          )
        : null}
    </div>
  )
}

/** The check of a move as it is made: what the columns show may not be here yet. */
function useMoveCheck(groupProp: Property | undefined, laneProp: Property | undefined) {
  const { t } = useTranslation('databases')
  const { database, actions } = useDatabaseContext()
  const queryClient = useQueryClient()
  const names = useRuleNames(groupProp)
  const laneNames = useRuleNames(laneProp)
  return useCallback(
    async (row: Row, changes: [Property, GroupKey][]): Promise<string | null> => {
      const status = changes.find(([prop]) => rulesOf(prop).length)![0]
      const value = actions.currentCellValue(row, status)
      const query = movesQuery(queryClient, database.id, [{ id: row.id, value }])
      // Without an answer the server judges the move as it is written.
      const moves = await queryClient.fetchQuery(query).catch(() => null)
      for (const [prop, key] of changes) {
        if (!rulesOf(prop).length) continue
        const current = actions.currentCellValue(row, prop)
        const { allowed, total, move } = moveOf(
          prop,
          [{ id: row.id, value: current }],
          moves?.rows,
          key,
        )
        if (allowed === total) continue
        return key === null
          ? t('moves.notEmpty')
          : refusalText(move, prop, prop.id === groupProp?.id ? names : laneNames, t)
      }
      return null
    },
    [actions, queryClient, database.id, groupProp?.id, names, laneNames, t],
  )
}

/** Why the card held cannot come to each column, as the rules of its status say. */
function useRefusals(
  row: Row | undefined,
  groupProp: Property | undefined,
  groups: QueryGroup[],
  lane: LaneState | null,
): Map<GroupKey, string> {
  const { t } = useTranslation('databases')
  const { database, actions } = useDatabaseContext()
  const ruled = [groupProp, lane?.prop].find((prop) => rulesOf(prop).length)
  const held = row && ruled ? [{ id: row.id, value: actions.currentCellValue(row, ruled) }] : []
  const moves = useMoves(database.id, held, held.length > 0).data
  const names = useRuleNames(groupProp)
  const laneNames = useRuleNames(lane?.prop)
  const refusals = new Map<GroupKey, string>()
  if (!row || !moves?.rows || !groupProp) return refusals
  const say = (prop: Property, key: GroupKey, known: typeof names) => {
    if (!rulesOf(prop).length) return undefined
    const value = actions.currentCellValue(row, prop)
    const { allowed, total, move } = moveOf(prop, [{ id: row.id, value }], moves.rows, key)
    if (allowed === total) return undefined
    return key === null ? t('moves.notEmpty') : refusalText(move, prop, known, t)
  }
  const whole = lane ? say(lane.prop, lane.group.key, laneNames) : undefined
  for (const { key } of groups) {
    const reason = whole ?? say(groupProp, key, names)
    if (reason) refusals.set(key, reason)
  }
  return refusals
}

interface ColumnProps {
  order: number
  group: QueryGroup
  groupProp: Property
  width: number
  properties: Property[]
  /** See `RowsOptions`. */
  emptyAt?: number
  dragging: Dragging | null
  /** Why the card held cannot come here. */
  refusal?: string
  canArrangeGroups: boolean
  first: boolean
  last: boolean
  onPointerDown: (event: ReactPointerEvent<HTMLElement>, row: Row, key: GroupKey) => void
  onCardKey: (event: KeyboardEvent<HTMLElement>, row: Row, key: GroupKey) => void
  onMove: (step: -1 | 1) => void
  onHide: () => void
}

const BoardColumn = memo(function BoardColumn({
  group,
  emptyAt,
  order,
  groupProp,
  width,
  properties,
  dragging,
  refusal,
  canArrangeGroups,
  first,
  last,
  onPointerDown,
  onCardKey,
  onMove,
  onHide,
}: ColumnProps) {
  const { t } = useTranslation('databases')
  const {
    database,
    canEdit: canEditRows,
    actions,
    cells,
    learnUsers,
    openRow,
  } = useDatabaseContext()
  const starts = useStarts(database.id, rulesOf(groupProp).length > 0).data
  const canAddRows =
    useCanAddRows() &&
    // Where a new row cannot start, one is added elsewhere and moved here.
    (!starts ||
      group.key === null ||
      starts.some(
        (move) =>
          move.property_id === groupProp.id &&
          move.option_id === group.key &&
          move.state === 'allowed',
      ))
  const canEdit = canEditRows && !groupProp.synced
  const canEditView = useCanEditView()
  const { spec, config } = useViewControls()
  const name = groupName(groupProp, group, cells, t, config.group_dates_by)
  const titleProperty = database.properties.find((prop) => prop.type === 'title')
  const newRow = useNewRow()
  const query = useRows(database.id, spec, { group: group.key, pageSize: PAGE, emptyAt })
  const rows = useMemo(() => flattenRows(query.data), [query.data])
  useReportRows(
    rows,
    query.isError ? null : { spec, group: group.key, pageSize: PAGE },
    order,
    !query.isPlaceholderData,
  )
  const [naming, setNaming] = useState<string | null>(null)
  useEffect(() => {
    const users = query.data?.pages.flatMap((page) => page.users) ?? []
    if (users.length) learnUsers(users)
  }, [query.data, learnUsers])

  const target = dragging?.target.key === group.key ? dragging.target.index : null
  // Where each card stands once the moved one is taken out: the drop line goes before `target`.
  const movingId = dragging?.row.id
  const placed = useMemo(() => placeCards(rows, movingId), [rows, movingId])
  const settled = placed.filter((entry) => !entry.moving).length

  async function addCard() {
    const row = await newRow({
      values: newRowInGroup(groupProp, group.key),
      open: false,
    })
    if (row) setNaming(row.id)
  }

  return (
    <section
      data-board-column={String(group.key)}
      aria-label={t('board.column', {
        count: group.count,
        name,
      })}
      className={cn(
        // No fill of its own: the cards carry the border, the column only its header.
        'flex shrink-0 snap-start flex-col rounded-lg p-1.5 transition-colors duration-(--duration-fast)',
        target !== null &&
          dragging?.fromKey !== group.key &&
          (refusal ? 'bg-subtle' : 'bg-secondary-soft/50'),
        refusal && target === null && 'opacity-50',
      )}
      style={{ width }}
    >
      <header className="group/column flex h-9 items-center gap-1.5 px-1.5">
        <GroupLabel prop={groupProp} group={group} />
        <span className="text-xs font-medium text-fg-subtle tabular-nums">{group.count}</span>
        <span className="flex-1" />
        {canEditView ? <BoardCalculationButton /> : null}
        {canArrangeGroups ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <IconButton
                size="xs"
                label={t('board.columnActions')}
                icon={<Ellipsis aria-hidden className="size-3.5" />}
                className="opacity-0 group-hover/column:opacity-100 focus-visible:opacity-100 data-[state=open]:opacity-100 pointer-coarse:opacity-100"
              />
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem
                icon={<ChevronLeft aria-hidden />}
                disabled={first}
                onSelect={() => onMove(-1)}
              >
                {t('board.moveLeft')}
              </DropdownMenuItem>
              <DropdownMenuItem
                icon={<ChevronRight aria-hidden />}
                disabled={last}
                onSelect={() => onMove(1)}
              >
                {t('board.moveRight')}
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem icon={<EyeOff aria-hidden />} onSelect={onHide}>
                {t('board.hide')}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
        {canAddRows ? (
          <IconButton
            size="xs"
            label={t('board.addIn', { name })}
            icon={<Plus aria-hidden className="size-3.5" />}
            onClick={() => void addCard()}
          />
        ) : null}
      </header>
      <BoardCalculationLine groupKey={group.key} />
      {refusal && target !== null ? (
        <p aria-hidden className="mb-1.5 rounded-md bg-warning-soft px-2 py-1.5 text-xs">
          {refusal}
        </p>
      ) : null}
      <ol className="grid min-h-12 gap-1.5 pb-1">
        {query.isPending ? (
          <li>
            <Skeleton className="h-16 w-full rounded-md" />
          </li>
        ) : null}
        {placed.map(({ row, moving: isMoving, position }) => {
          const showLine = target !== null && !refusal && !isMoving && position === target
          return (
            <li key={row.id} className="relative">
              {showLine ? <DropLine /> : null}
              {naming === row.id ? (
                <NameCard
                  row={row}
                  onDone={(title) => {
                    setNaming(null)
                    if (title && titleProperty) void actions.editCell(row, titleProperty, title)
                  }}
                />
              ) : (
                <RowCard
                  row={row}
                  properties={properties}
                  data-card-id={row.id}
                  data-database-row-id={row.id}
                  tabIndex={0}
                  role="button"
                  aria-roledescription={t('board.card')}
                  aria-describedby="board-help"
                  aria-pressed={isMoving && !dragging?.pointer ? true : undefined}
                  onPointerDown={(event) => onPointerDown(event, row, group.key)}
                  onClick={(event) => {
                    if (!dragging && !(event.target as HTMLElement).closest('a,button'))
                      openRow(row)
                  }}
                  onKeyDown={(event) => onCardKey(event, row, group.key)}
                  className={cn(
                    'cursor-pointer select-none outline-offset-1',
                    canEdit && 'cursor-grab active:cursor-grabbing',
                    isMoving && dragging?.pointer && 'border-dashed opacity-40 shadow-none',
                    isMoving && !dragging?.pointer && 'ring-2 ring-focus',
                  )}
                />
              )}
            </li>
          )
        })}
        {target !== null && settled <= target ? (
          <li className="relative h-1">
            <DropLine />
          </li>
        ) : null}
      </ol>
      {query.hasNextPage ? (
        <Button
          size="sm"
          variant="ghost"
          className="justify-start"
          onClick={() => void query.fetchNextPage()}
          loading={query.isFetchingNextPage}
        >
          {t('rows.loadMore', { count: Math.min(PAGE, group.count - rows.length) })}
        </Button>
      ) : null}
      {canAddRows ? (
        <Button
          size="sm"
          variant="ghost"
          className="justify-start text-fg-subtle"
          onClick={() => void addCard()}
        >
          <Plus aria-hidden className="size-3.5" />
          {t('rows.new')}
        </Button>
      ) : null}
      <p id="board-help" className="sr-only">
        {canEdit ? t('board.help') : t('board.helpReader')}
      </p>
    </section>
  )
})

function placeCards(rows: Row[], movingId: string | undefined) {
  const placed: { row: Row; moving: boolean; position: number }[] = []
  let position = 0
  for (const row of rows) {
    const moving = row.id === movingId
    placed.push({ row, moving, position })
    if (!moving) position += 1
  }
  return placed
}

function DropLine() {
  return (
    <span aria-hidden className="absolute inset-x-1 -top-[4px] h-0.5 rounded-full bg-secondary" />
  )
}

function NameCard({ row, onDone }: { row: Row; onDone: (title: string) => void }) {
  const { t } = useTranslation('databases')
  const [title, setTitle] = useState(row.title)
  const done = useRef(false)
  const finish = (value: string) => {
    if (done.current) return
    done.current = true
    onDone(value.trim())
  }
  return (
    <div className="rounded-md border border-focus bg-surface px-3 py-2 shadow-control ring-2 ring-focus-soft">
      <input
        autoFocus
        aria-label={t('board.cardTitle')}
        value={title}
        maxLength={255}
        placeholder={t('untitled')}
        onChange={(event) => setTitle(event.target.value)}
        onBlur={() => finish(title)}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.preventDefault()
            finish(title)
          } else if (event.key === 'Escape') {
            event.preventDefault()
            finish('')
          }
        }}
        className="w-full bg-transparent text-sm font-semibold caret-accent outline-none placeholder:text-fg-disabled"
      />
    </div>
  )
}

/** A board needs a property to make its columns from. */
function BoardSetup() {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const canEdit = useCanEditView()
  const controls = useViewControls()
  const options = database.properties.filter((prop) => GROUPABLE_TYPES.has(prop.type))
  return (
    <div className="px-4 py-10 sm:px-0">
      <EmptyState
        titleAs="h2"
        title={t('board.setupTitle')}
        description={options.length ? t('board.setup') : t('board.setupNone')}
        actions={
          canEdit && options.length ? (
            <Select
              aria-label={t('group.title')}
              value=""
              onChange={(event) => controls.saveConfig({ group_by: event.target.value || null })}
              className="w-56"
            >
              <option value="">{t('board.choose')}</option>
              {options.map((prop) => (
                <option key={prop.id} value={prop.id}>
                  {prop.name}
                </option>
              ))}
            </Select>
          ) : undefined
        }
      />
    </div>
  )
}
