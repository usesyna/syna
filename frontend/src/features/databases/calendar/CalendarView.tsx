import { ChevronLeft, ChevronRight, Plus } from 'lucide-react'
import { useCallback, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent as ReactPointerEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, IconButton } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { useAnnounce } from '../components/Announcer'
import { useCanAddRows, useCanEditView, useDatabaseContext } from '../context'
import {
  addDays,
  addMonths,
  daySpan,
  daysBetween,
  isSameDay,
  layoutSpans,
  monthGrid,
  shiftIso,
  startOfMonth,
  toIsoDay,
  weekDays,
  weekStartFor,
} from '../model/dates'
import type { DateValue, Row } from '../model/types'
import { useNewRow } from '../useNewRow'
import { useViewControls } from '../viewContext'
import { RANGE_LIMIT, useDateProperty, useRangeRows } from './useRangeRows'

type Mode = 'month' | 'week'
const LANE = 24
const MONTH_LANES = 3

/** The calendar layout: rows on the days of their date, by month or by week. */
export function CalendarView() {
  const { t, i18n } = useTranslation('databases')
  const locale = i18n.language
  const { actions, openRow } = useDatabaseContext()
  const canAddRows = useCanAddRows()
  const canEditView = useCanEditView()
  const { saveConfig, saved } = useViewControls()
  const announce = useAnnounce()
  const newRow = useNewRow()
  const { prop, movable } = useDateProperty()
  const weekStart = weekStartFor(locale)
  // On a phone a month of seven columns is unreadable: start with the week, as a list of days.
  const phone = !useMediaQuery('(min-width: 40rem)')
  const [mode, setMode] = useState<Mode>(() => (phone ? 'week' : 'month'))
  const [anchor, setAnchor] = useState(() => new Date())
  const today = new Date()
  const weeks = useMemo(
    () => (mode === 'month' ? monthGrid(anchor, weekStart) : [weekDays(anchor, weekStart)]),
    [mode, anchor, weekStart],
  )
  const first = weeks[0]![0]!
  const last = weeks.at(-1)!.at(-1)!
  const { rows, loading, truncated } = useRangeRows(prop, first, last)
  const gridRef = useRef<HTMLDivElement>(null)
  const [drag, setDrag] = useState<{ id: string; delta: number } | null>(null)

  const spans = useMemo(
    () =>
      rows
        .map((row) => {
          const span = prop
            ? daySpan(
                prop.type === 'date'
                  ? (row.values[prop.id] as DateValue | null)
                  : { start: String(row.values[prop.id] ?? ''), end: null },
              )
            : null
          return span ? { id: row.id, row, ...span } : null
        })
        .filter((item): item is { id: string; row: Row; start: Date; end: Date } => item !== null),
    [rows, prop],
  )
  const byId = useMemo(() => new Map(spans.map((item) => [item.id, item])), [spans])
  const dragged = drag ? byId.get(drag.id) : undefined
  const landing =
    dragged && drag
      ? { start: addDays(dragged.start, drag.delta), end: addDays(dragged.end, drag.delta) }
      : null

  const move = useCallback(
    (row: Row, days: number) => {
      if (!prop || !movable || days === 0) return
      const value = row.values[prop.id] as DateValue | null
      if (!value) return
      const next = {
        start: shiftIso(value.start, days),
        end: value.end ? shiftIso(value.end, days) : null,
      }
      void actions.editCell(row, prop, next)
      announce(
        t('calendar.moved', {
          title: row.title || t('untitled'),
          date: toIsoDay(addDays(daySpan(value)!.start, days)),
        }),
      )
    },
    [prop, movable, actions, announce, t],
  )

  /** The day under the pointer, from the grid's geometry. */
  const dayAt = useCallback(
    (x: number, y: number): Date | null => {
      const grid = gridRef.current
      if (!grid) return null
      const rect = grid.getBoundingClientRect()
      if (x < rect.left || x > rect.right || y < rect.top || y > rect.bottom) return null
      const column = Math.min(6, Math.floor(((x - rect.left) / rect.width) * 7))
      const week = Math.min(
        weeks.length - 1,
        Math.floor(((y - rect.top) / rect.height) * weeks.length),
      )
      return weeks[week]![column]!
    },
    [weeks],
  )

  function startDrag(event: ReactPointerEvent<HTMLElement>, row: Row) {
    if (!movable || event.button !== 0) return
    const origin = dayAt(event.clientX, event.clientY)
    if (!origin) return
    const start = { x: event.clientX, y: event.clientY }
    let active = false
    let delta = 0
    const onMove = (move: PointerEvent) => {
      if (!active && Math.hypot(move.clientX - start.x, move.clientY - start.y) < 4) return
      if (!active) {
        active = true
        document.body.style.userSelect = 'none'
        setDrag({ id: row.id, delta: 0 })
      }
      const day = dayAt(move.clientX, move.clientY)
      if (!day) return
      const next = daysBetween(origin, day)
      if (next !== delta) {
        delta = next
        setDrag({ id: row.id, delta })
      }
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      document.body.style.userSelect = ''
      setDrag(null)
      if (active) move(row, delta)
      else openRow(row)
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  function onEventKey(event: KeyboardEvent<HTMLElement>, row: Row) {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      openRow(row)
      return
    }
    if (!event.altKey || !movable) return
    const steps: Record<string, number> = {
      ArrowLeft: -1,
      ArrowRight: 1,
      ArrowUp: -7,
      ArrowDown: 7,
    }
    const step = steps[event.key]
    if (step === undefined) return
    event.preventDefault()
    move(row, step)
  }

  async function create(day: Date) {
    if (!prop || prop.type !== 'date') return
    await newRow({ values: { [prop.id]: { start: toIsoDay(day), end: null } } })
  }

  const label =
    mode === 'month'
      ? new Intl.DateTimeFormat(locale, { month: 'long', year: 'numeric' }).format(anchor)
      : `${new Intl.DateTimeFormat(locale, { day: 'numeric', month: 'short' }).format(first)} – ${new Intl.DateTimeFormat(locale, { day: 'numeric', month: 'short', year: 'numeric' }).format(last)}`

  if (!prop) {
    return (
      <div className="px-4 py-10 sm:px-0">
        <EmptyState
          titleAs="h2"
          title={t('calendar.setupTitle')}
          description={t('calendar.setup')}
        />
      </div>
    )
  }

  const weekdayNames = weeks[0]!.map((day) =>
    new Intl.DateTimeFormat(locale, { weekday: 'short' }).format(day),
  )
  const lanes = mode === 'month' ? MONTH_LANES : 12

  return (
    <div className="px-4 pt-1 pb-6 sm:px-0">
      <div className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1.5">
        <h2 className="mr-auto w-full font-display sm:w-auto text-lg font-semibold tracking-heading first-letter:uppercase">
          {label}
        </h2>
        {truncated ? (
          <span className="text-xs text-fg-subtle">
            {t('calendar.truncated', { count: RANGE_LIMIT })}
          </span>
        ) : null}
        <SegmentedControl<Mode>
          label={t('calendar.mode')}
          value={mode}
          onValueChange={setMode}
          options={[
            { value: 'month', label: t('calendar.month') },
            { value: 'week', label: t('calendar.week') },
          ]}
        />
        <Button size="sm" variant="secondary" onClick={() => setAnchor(new Date())}>
          {t('calendar.today')}
        </Button>
        <IconButton
          label={mode === 'month' ? t('calendar.previousMonth') : t('calendar.previousWeek')}
          icon={<ChevronLeft aria-hidden />}
          onClick={() =>
            setAnchor(mode === 'month' ? addMonths(startOfMonth(anchor), -1) : addDays(anchor, -7))
          }
        />
        <IconButton
          label={mode === 'month' ? t('calendar.nextMonth') : t('calendar.nextWeek')}
          icon={<ChevronRight aria-hidden />}
          onClick={() =>
            setAnchor(mode === 'month' ? addMonths(startOfMonth(anchor), 1) : addDays(anchor, 7))
          }
        />
      </div>
      {!saved.date_property && canEditView ? (
        <p className="mb-2 text-xs text-fg-subtle">
          {t('calendar.usingProperty', { name: prop.name })}{' '}
          <button
            type="button"
            className="cursor-pointer font-semibold text-secondary-text hover:underline"
            onClick={() => saveConfig({ date_property: prop.id })}
          >
            {t('calendar.keep')}
          </button>
        </p>
      ) : null}
      {phone && mode === 'week' ? (
        <ol className="divide-y divide-border rounded-md border border-border" aria-label={label}>
          {weeks[0]!.map((day) => {
            const events = spans.filter((item) => item.start <= day && item.end >= day)
            return (
              <li key={toIsoDay(day)} className="flex gap-3 px-3 py-2.5">
                <span
                  className={cn(
                    'grid size-9 shrink-0 place-items-center rounded-full text-sm font-semibold tabular-nums',
                    isSameDay(day, today) ? 'bg-accent text-on-accent' : 'bg-subtle text-fg-muted',
                  )}
                >
                  {day.getDate()}
                </span>
                <div className="grid min-w-0 flex-1 gap-1">
                  <span className="text-xs font-semibold text-fg-subtle first-letter:uppercase">
                    {new Intl.DateTimeFormat(locale, { weekday: 'long' }).format(day)}
                  </span>
                  {events.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      data-database-row-id={item.row.id}
                      onClick={() => openRow(item.row)}
                      className="min-w-0 cursor-pointer truncate rounded-xs border border-border-strong bg-raised px-2 py-1 text-left text-sm font-medium"
                    >
                      {item.row.title || t('untitled')}
                    </button>
                  ))}
                  {canAddRows && prop.type === 'date' ? (
                    <button
                      type="button"
                      onClick={() => void create(day)}
                      className="w-fit cursor-pointer text-xs font-medium text-fg-subtle hover:text-fg"
                    >
                      + {t('rows.new')}
                    </button>
                  ) : null}
                </div>
              </li>
            )
          })}
        </ol>
      ) : (
        <div className="overflow-hidden rounded-md border border-border">
          <div
            className="grid grid-cols-7 border-b border-border bg-subtle text-xs font-semibold text-fg-subtle"
            aria-hidden
          >
            {weekdayNames.map((name, index) => (
              <span key={index} className="truncate px-2 py-1.5">
                {name}
              </span>
            ))}
          </div>
          <div
            ref={gridRef}
            role="grid"
            aria-label={label}
            aria-busy={loading || undefined}
            className="relative"
          >
            {weeks.map((week) => {
              const placed = layoutSpans(spans, week[0]!, 7)
              const perDay = week.map(
                (_, column) =>
                  placed.filter((item) => column >= item.column && column < item.column + item.span)
                    .length,
              )
              const height =
                mode === 'month'
                  ? 120
                  : Math.max(320, (Math.max(0, ...placed.map((item) => item.lane)) + 2) * LANE + 40)
              return (
                <div
                  key={toIsoDay(week[0]!)}
                  role="row"
                  className="relative grid grid-cols-7 border-b border-border last:border-b-0"
                  style={{ height }}
                >
                  {week.map((day, column) => {
                    const outside = mode === 'month' && day.getMonth() !== anchor.getMonth()
                    const hiddenCount = Math.max(0, perDay[column]! - lanes)
                    return (
                      <div
                        key={toIsoDay(day)}
                        role="gridcell"
                        aria-label={new Intl.DateTimeFormat(locale, { dateStyle: 'full' }).format(
                          day,
                        )}
                        onDoubleClick={() => canAddRows && void create(day)}
                        className={cn(
                          'group/day relative border-r border-border px-1.5 pt-1 last:border-r-0',
                          outside && 'bg-subtle/60',
                          'transition-colors duration-(--duration-fast)',
                          landing &&
                            day >= landing.start &&
                            day <= landing.end &&
                            'bg-secondary-soft',
                        )}
                      >
                        <div className="flex items-center justify-between">
                          <span
                            className={cn(
                              'grid size-6 place-items-center rounded-full text-xs tabular-nums',
                              outside ? 'text-fg-disabled' : 'text-fg-muted',
                              isSameDay(day, today) && 'bg-accent font-bold text-on-accent',
                            )}
                          >
                            {day.getDate()}
                          </span>
                          {canAddRows && prop.type === 'date' ? (
                            <button
                              type="button"
                              aria-label={t('calendar.addOn', {
                                date: new Intl.DateTimeFormat(locale, {
                                  dateStyle: 'medium',
                                }).format(day),
                              })}
                              onClick={() => void create(day)}
                              className="grid size-5 cursor-pointer place-items-center rounded-xs text-fg-subtle opacity-0 group-hover/day:opacity-100 hover:bg-muted hover:text-fg focus-visible:opacity-100 pointer-coarse:opacity-100"
                            >
                              <Plus aria-hidden className="size-3.5" />
                            </button>
                          ) : null}
                        </div>
                        {hiddenCount > 0 ? (
                          <button
                            type="button"
                            onClick={() => {
                              setAnchor(day)
                              setMode('week')
                            }}
                            className="absolute bottom-1 left-1 cursor-pointer rounded-xs px-1 text-2xs font-semibold text-fg-subtle hover:bg-muted hover:text-fg"
                          >
                            {t('calendar.more', { count: hiddenCount })}
                          </button>
                        ) : null}
                      </div>
                    )
                  })}
                  {placed
                    .filter((item) => item.lane < lanes)
                    .map((item) => {
                      const entry = byId.get(item.id)!
                      const lifted = drag?.id === item.id
                      return (
                        <div
                          key={item.id}
                          role="button"
                          tabIndex={0}
                          aria-label={t('calendar.event', {
                            title: entry.row.title || t('untitled'),
                            date: new Intl.DateTimeFormat(locale, { dateStyle: 'medium' }).format(
                              entry.start,
                            ),
                          })}
                          aria-describedby={movable ? 'calendar-help' : undefined}
                          onPointerDown={(event) => startDrag(event, entry.row)}
                          onKeyDown={(event) => onEventKey(event, entry.row)}
                          className={cn(
                            'absolute flex h-[21px] cursor-pointer items-center truncate rounded-xs border border-border-strong bg-raised px-1.5 text-xs font-medium shadow-control select-none',
                            'transition-[transform,box-shadow] duration-(--duration-fast) ease-out hover:border-fg-disabled',
                            movable && 'cursor-grab active:cursor-grabbing',
                            item.continuesBefore && 'rounded-l-none border-l-0',
                            item.continuesAfter && 'rounded-r-none border-r-0',
                            lifted && 'border-dashed opacity-50 shadow-none',
                          )}
                          style={{
                            top: 30 + item.lane * LANE,
                            left: `calc(${(item.column / 7) * 100}% + 4px)`,
                            width: `calc(${(item.span / 7) * 100}% - 8px)`,
                          }}
                        >
                          {entry.row.icon ? (
                            <span aria-hidden className="mr-1">
                              {entry.row.icon}
                            </span>
                          ) : null}
                          <span className={cn('truncate', !entry.row.title && 'text-fg-subtle')}>
                            {entry.row.title || t('untitled')}
                          </span>
                        </div>
                      )
                    })}
                </div>
              )
            })}
            {loading ? (
              <div className="absolute inset-0 grid place-items-center bg-surface/60">
                <Skeleton className="w-40" />
              </div>
            ) : null}
          </div>
        </div>
      )}
      <p id="calendar-help" className="sr-only">
        {t('calendar.help')}
      </p>
    </div>
  )
}
