import { useVirtualizer } from '@tanstack/react-virtual'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent as ReactPointerEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { RANGE_LIMIT, useDateProperty, useRangeRows } from '../calendar/useRangeRows'
import { useAnnounce } from '../components/Announcer'
import { useDatabaseContext } from '../context'
import {
  addDays,
  DAY_WIDTH,
  daySpan,
  daysBetween,
  isDayString,
  shiftIso,
  startOfDay,
  timelineRange,
  weekStartFor,
} from '../model/dates'
import type { TimelineScale } from '../model/dates'
import type { DateValue, Row } from '../model/types'
import { arrowsBetween, dependencyOf, linkedIds } from './dependencies'

const ROW = 36
const TITLES = 220
const SCALE = 48

type Gesture = { id: string; mode: 'move' | 'start' | 'end'; days: number }
/** An arrow being drawn by hand from a row to the one that will wait for it. */
type Drawing = { from: string; x: number; y: number; to: string | null }

/** The timeline layout: each row a bar from its start to its end, moved and stretched by hand. */
export function TimelineView() {
  const { t, i18n } = useTranslation('databases')
  const locale = i18n.language
  const { database, openRow, actions, canEdit } = useDatabaseContext()
  const announce = useAnnounce()
  const { prop, movable } = useDateProperty()
  const [scale, setScale] = useState<TimelineScale>('month')
  const [center, setCenter] = useState(() => new Date())
  const range = useMemo(() => timelineRange(center, scale), [center, scale])
  const dayWidth = DAY_WIDTH[scale]
  const end = addDays(range.start, range.days - 1)
  const { rows, loading, truncated } = useRangeRows(prop, range.start, end)
  const scroller = useRef<HTMLDivElement>(null)
  const [gesture, setGesture] = useState<Gesture | null>(null)
  const [drawing, setDrawing] = useState<Drawing | null>(null)
  const track = useRef<HTMLDivElement>(null)
  const dependency = dependencyOf(database.properties)
  // The stretch of the track in view, for the arrows that lead to bars out of sight.
  const [view, setView] = useState({ left: 0, width: 800 })
  useEffect(() => {
    const element = scroller.current
    if (!element) return
    let frame = 0
    const measure = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() =>
        setView({ left: element.scrollLeft, width: element.clientWidth - TITLES }),
      )
    }
    measure()
    element.addEventListener('scroll', measure, { passive: true })
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => {
      cancelAnimationFrame(frame)
      element.removeEventListener('scroll', measure)
      observer.disconnect()
    }
  }, [])
  // eslint-disable-next-line react-hooks/incompatible-library -- rows re-render on scroll anyway
  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scroller.current,
    estimateSize: () => ROW,
    overscan: 8,
    // The scale above the rows.
    scrollMargin: SCALE,
  })
  const today = startOfDay(new Date())
  const weekStart = weekStartFor(locale)

  // Open on today, a few days in from the left.
  useLayoutEffect(() => {
    const element = scroller.current
    if (!element) return
    element.scrollLeft = Math.max(0, (daysBetween(range.start, center) - 4) * dayWidth)
  }, [range.start, center, dayWidth])

  const write = useCallback(
    (row: Row, mode: Gesture['mode'], days: number) => {
      if (!prop || days === 0) return
      const value = row.values[prop.id] as DateValue | null
      if (!value) return
      let next: DateValue
      if (mode === 'move')
        next = {
          start: shiftIso(value.start, days),
          end: value.end ? shiftIso(value.end, days) : null,
        }
      else if (mode === 'start') {
        const start = shiftIso(value.start, days)
        const finish = value.end ?? value.start
        next = start > finish ? { start: finish, end: finish } : { start, end: finish }
      } else {
        const finish = shiftIso(value.end ?? value.start, days)
        next =
          finish < value.start
            ? { start: value.start, end: value.start }
            : { start: value.start, end: finish }
      }
      if (next.end === next.start) next = { start: next.start, end: null }
      void actions.editCell(row, prop, next)
      announce(
        t(mode === 'move' ? 'timeline.moved' : 'timeline.resized', {
          title: row.title || t('untitled'),
          start: next.start.slice(0, 10),
          end: (next.end ?? next.start).slice(0, 10),
        }),
      )
    },
    [prop, actions, announce, t],
  )

  function startGesture(event: ReactPointerEvent<HTMLElement>, row: Row, mode: Gesture['mode']) {
    if (event.button !== 0) return
    event.stopPropagation()
    if (!movable) {
      if (mode === 'move') openRow(row)
      return
    }
    const startX = event.clientX
    let active = false
    let days = 0
    const onMove = (move: PointerEvent) => {
      const dx = move.clientX - startX
      if (!active && Math.abs(dx) < 4) return
      if (!active) {
        active = true
        document.body.style.userSelect = 'none'
      }
      const next = Math.round(dx / dayWidth)
      if (next !== days || !active) {
        days = next
      }
      setGesture({ id: row.id, mode, days })
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      document.body.style.userSelect = ''
      setGesture(null)
      if (active) write(row, mode, days)
      else if (mode === 'move') openRow(row)
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  /** Draws an arrow from the end of a bar: the row it is dropped on waits for this one. */
  function startArrow(event: ReactPointerEvent<HTMLElement>, row: Row) {
    if (event.button !== 0 || !dependency) return
    event.stopPropagation()
    event.preventDefault()
    const at = (move: PointerEvent): Drawing | null => {
      const box = track.current?.getBoundingClientRect()
      if (!box) return null
      const y = move.clientY - box.top
      const target = rows[Math.floor(y / ROW)]
      return {
        from: row.id,
        x: move.clientX - box.left - TITLES,
        y,
        to: target && target.id !== row.id ? target.id : null,
      }
    }
    const onMove = (move: PointerEvent) => setDrawing(at(move))
    const stop = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      window.removeEventListener('pointercancel', stop)
      document.body.style.userSelect = ''
      setDrawing(null)
    }
    const onUp = (up: PointerEvent) => {
      stop()
      const target = rows.find((item) => item.id === at(up)?.to)
      if (!target) return
      const waits = linkedIds(target, dependency)
      if (waits.includes(row.id)) return
      void actions.editCell(
        target,
        dependency,
        dependency.config.single ? [row.id] : [...waits, row.id],
      )
      announce(
        t('timeline.linked', {
          title: target.title || t('untitled'),
          other: row.title || t('untitled'),
        }),
      )
    }
    document.body.style.userSelect = 'none'
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', stop)
  }

  function onBarKey(event: KeyboardEvent<HTMLElement>, row: Row) {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      openRow(row)
      return
    }
    if (!movable || !event.altKey || (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight'))
      return
    event.preventDefault()
    write(row, event.shiftKey ? 'end' : 'move', event.key === 'ArrowLeft' ? -1 : 1)
  }

  if (!prop) {
    return (
      <div className="px-4 py-10 sm:px-0">
        <EmptyState
          titleAs="h2"
          title={t('calendar.setupTitle')}
          description={t('timeline.setup')}
        />
      </div>
    )
  }

  const width = range.days * dayWidth
  const days = Array.from({ length: range.days }, (_, index) => addDays(range.start, index))
  const months = days.filter((day, index) => index === 0 || day.getDate() === 1)
  const ticks = scale === 'week' ? days : days.filter((day) => day.getDay() === weekStart)
  const todayLeft = daysBetween(range.start, today) * dayWidth
  const items = virtualizer.getVirtualItems()

  /** The days a row covers from the start of the range, as the hand moving it leaves them. */
  function placeOf(row: Row) {
    const value = prop && (row.values[prop.id] as DateValue | string | null)
    const span = value && daySpan(typeof value === 'string' ? { start: value, end: null } : value)
    if (!span) return null
    const active = gesture?.id === row.id ? gesture : null
    const shiftStart = active && active.mode !== 'end' ? active.days : 0
    const shiftEnd = active && active.mode !== 'start' ? active.days : 0
    const from = Math.min(
      daysBetween(range.start, span.start) + shiftStart,
      daysBetween(range.start, span.end) + shiftEnd,
    )
    const length = Math.max(1, daysBetween(span.start, span.end) + 1 + shiftEnd - shiftStart)
    return { span, active, left: from * dayWidth, right: (from + length) * dayWidth }
  }

  const arrows =
    dependency && items.length
      ? arrowsBetween(
          rows,
          dependency,
          (row) => placeOf(row),
          { first: items[0]!.index, last: items[items.length - 1]!.index },
          ROW,
        )
      : []

  return (
    <div className="px-4 pt-1 pb-6 sm:px-0">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        {truncated ? (
          <span className="mr-auto text-xs text-fg-subtle">
            {t('calendar.truncated', { count: RANGE_LIMIT })}
          </span>
        ) : (
          <span className="mr-auto" />
        )}
        <SegmentedControl<TimelineScale>
          label={t('timeline.zoom')}
          value={scale}
          onValueChange={setScale}
          options={[
            { value: 'week', label: t('timeline.weeks') },
            { value: 'month', label: t('timeline.months') },
            { value: 'quarter', label: t('timeline.quarters') },
          ]}
        />
        <Button size="sm" variant="secondary" onClick={() => setCenter(new Date())}>
          {t('calendar.today')}
        </Button>
      </div>
      <div
        ref={scroller}
        role="grid"
        aria-label={t('timeline.label', { name: prop.name })}
        aria-busy={loading || undefined}
        aria-describedby={movable ? 'timeline-help' : undefined}
        className="relative max-h-[70vh] overflow-auto overscroll-contain rounded-md border border-border"
      >
        <div className="relative" style={{ width: TITLES + width }}>
          {/* Scale */}
          <div role="row" className="sticky top-0 z-20 flex h-12 border-b border-border bg-surface">
            <div
              role="columnheader"
              className="sticky left-0 z-10 flex w-(--titles) shrink-0 items-end border-r border-border bg-surface px-3 pb-1.5 text-xs font-semibold text-fg-subtle"
              style={{ '--titles': `${TITLES}px` } as React.CSSProperties}
            >
              {t('timeline.rows')}
            </div>
            <div className="relative" style={{ width }} aria-hidden>
              {months.map((day) => (
                <span
                  key={`m-${day.toISOString()}`}
                  className="absolute top-1 truncate pl-1.5 text-xs font-semibold text-fg first-letter:uppercase"
                  style={{ left: daysBetween(range.start, day) * dayWidth }}
                >
                  {new Intl.DateTimeFormat(locale, {
                    month: scale === 'quarter' ? 'short' : 'long',
                    year: 'numeric',
                  }).format(day)}
                </span>
              ))}
              {ticks.map((day) => (
                <span
                  key={`t-${day.toISOString()}`}
                  className={cn(
                    'absolute bottom-1 pl-1 text-2xs text-fg-subtle tabular-nums',
                    daysBetween(today, day) === 0 && 'font-bold text-accent-text',
                  )}
                  style={{ left: daysBetween(range.start, day) * dayWidth }}
                >
                  {scale === 'week'
                    ? new Intl.DateTimeFormat(locale, { weekday: 'narrow', day: 'numeric' }).format(
                        day,
                      )
                    : day.getDate()}
                </span>
              ))}
            </div>
          </div>
          {/* Grid lines and today */}
          <div
            aria-hidden
            className="pointer-events-none absolute top-12 bottom-0"
            style={{ left: TITLES, width }}
          >
            {ticks.map((day) => (
              <span
                key={day.toISOString()}
                className="absolute inset-y-0 border-l border-border/70"
                style={{ left: daysBetween(range.start, day) * dayWidth }}
              />
            ))}
            {todayLeft >= 0 && todayLeft <= width ? (
              <span
                className="absolute inset-y-0 w-0.5 bg-accent"
                style={{ left: todayLeft + dayWidth / 2 }}
              />
            ) : null}
          </div>
          {/* Rows */}
          {loading ? (
            <div className="grid gap-3 p-3">
              <Skeleton className="w-1/2" />
              <Skeleton className="w-1/3" />
            </div>
          ) : rows.length === 0 ? (
            <p className="sticky left-0 px-3 py-6 text-sm text-fg-subtle">{t('timeline.empty')}</p>
          ) : (
            <div ref={track} className="relative" style={{ height: virtualizer.getTotalSize() }}>
              {items.map((item) => {
                const row = rows[item.index]!
                const value = row.values[prop.id] as DateValue | string | null
                const place = placeOf(row)
                if (!place) return null
                const { span, active, left: barLeft, right: barRight } = place
                const timed = typeof value === 'object' && value && !isDayString(value.start)
                const before = barRight < view.left
                const after = barLeft > view.left + view.width
                return (
                  <div
                    key={row.id}
                    role="row"
                    aria-rowindex={item.index + 2}
                    className={cn(
                      'group/line absolute left-0 flex border-b border-border/70 hover:bg-subtle/60',
                      drawing?.to === row.id && 'bg-secondary-soft/60',
                    )}
                    style={{ height: ROW, top: item.start - SCALE, width: TITLES + width }}
                  >
                    <div
                      role="rowheader"
                      className="sticky left-0 z-10 flex shrink-0 items-center gap-1.5 border-r border-border bg-surface px-3 text-sm group-hover/line:bg-subtle"
                      style={{ width: TITLES }}
                    >
                      {row.icon ? <span aria-hidden>{row.icon}</span> : null}
                      <button
                        type="button"
                        data-database-row-id={row.id}
                        onClick={() => openRow(row)}
                        className={cn(
                          'min-w-0 cursor-pointer truncate text-left font-medium hover:underline',
                          !row.title && 'text-fg-subtle',
                        )}
                      >
                        {row.title || t('untitled')}
                      </button>
                    </div>
                    <div role="gridcell" className="relative" style={{ width }}>
                      <div
                        role="button"
                        tabIndex={0}
                        aria-label={t('timeline.bar', {
                          title: row.title || t('untitled'),
                          start: span.start.toLocaleDateString(locale),
                          end: span.end.toLocaleDateString(locale),
                        })}
                        onPointerDown={(event) => startGesture(event, row, 'move')}
                        onKeyDown={(event) => onBarKey(event, row)}
                        className={cn(
                          'group/bar absolute top-1.5 flex h-6 items-center overflow-hidden rounded-sm border border-secondary/40 bg-secondary-soft px-2 text-xs font-semibold text-secondary-text select-none',
                          'transition-shadow duration-(--duration-fast) hover:shadow-control',
                          movable && 'cursor-grab active:cursor-grabbing',
                          active && 'z-10 shadow-pop',
                          timed && 'border-dashed',
                        )}
                        style={{ left: barLeft + 1, width: barRight - barLeft - 2 }}
                      >
                        <span className="truncate">{row.title || t('untitled')}</span>
                        {movable ? (
                          <>
                            <span
                              aria-hidden
                              onPointerDown={(event) => startGesture(event, row, 'start')}
                              className="absolute inset-y-0 left-0 w-2 cursor-ew-resize rounded-l-sm opacity-0 group-hover/bar:bg-secondary/30 group-hover/bar:opacity-100"
                            />
                            <span
                              aria-hidden
                              onPointerDown={(event) => startGesture(event, row, 'end')}
                              className="absolute inset-y-0 right-0 w-2 cursor-ew-resize rounded-r-sm opacity-0 group-hover/bar:bg-secondary/30 group-hover/bar:opacity-100"
                            />
                          </>
                        ) : null}
                      </div>
                      {dependency && canEdit ? (
                        <span
                          aria-hidden
                          title={t('timeline.link')}
                          data-link-from={row.id}
                          onPointerDown={(event) => startArrow(event, row)}
                          className={cn(
                            'absolute top-3 z-10 size-3 cursor-crosshair rounded-full border-2 border-secondary bg-surface opacity-0',
                            'group-hover/line:opacity-100 pointer-coarse:opacity-100',
                            drawing?.from === row.id && 'opacity-100',
                          )}
                          style={{ left: barRight + 1 }}
                        />
                      ) : null}
                      {before || after ? (
                        <button
                          type="button"
                          aria-label={t('timeline.scrollTo', { title: row.title || t('untitled') })}
                          onClick={() => {
                            const element = scroller.current
                            if (element)
                              element.scrollTo({
                                left: Math.max(0, barLeft - 4 * dayWidth),
                                behavior: 'smooth',
                              })
                          }}
                          className="absolute top-1.5 grid h-6 w-6 cursor-pointer place-items-center rounded-sm border border-border-strong bg-raised text-fg-subtle shadow-control hover:text-fg"
                          style={{ left: before ? view.left + 6 : view.left + view.width - 30 }}
                        >
                          {before ? (
                            <ChevronLeft aria-hidden className="size-3.5" />
                          ) : (
                            <ChevronRight aria-hidden className="size-3.5" />
                          )}
                        </button>
                      ) : null}
                    </div>
                  </div>
                )
              })}
              {dependency ? (
                <svg
                  aria-hidden
                  data-testid="timeline-arrows"
                  className="pointer-events-none absolute top-0 z-[5] overflow-visible"
                  style={{ left: TITLES }}
                  width={width}
                  height={virtualizer.getTotalSize()}
                  fill="none"
                >
                  {arrows.map((arrow) => (
                    <g
                      key={arrow.key}
                      className={arrow.late ? 'text-danger' : 'text-fg-subtle'}
                      stroke="currentColor"
                      strokeWidth={1.5}
                      strokeLinejoin="round"
                    >
                      <path d={arrow.path} />
                      <path d={arrow.head} strokeLinecap="round" />
                    </g>
                  ))}
                  {drawing ? <DrawnArrow drawing={drawing} rows={rows} placeOf={placeOf} /> : null}
                </svg>
              ) : null}
            </div>
          )}
        </div>
      </div>
      <p id="timeline-help" className="sr-only">
        {t('timeline.help')}
      </p>
    </div>
  )
}

function DrawnArrow({
  drawing,
  rows,
  placeOf,
}: {
  drawing: Drawing
  rows: Row[]
  placeOf: (row: Row) => { right: number } | null
}) {
  const index = rows.findIndex((row) => row.id === drawing.from)
  const place = index < 0 ? null : placeOf(rows[index]!)
  if (!place) return null
  return (
    <line
      x1={place.right + 7}
      y1={index * ROW + ROW / 2}
      x2={drawing.x}
      y2={drawing.y}
      className="stroke-secondary"
      strokeWidth={1.5}
      strokeDasharray="4 3"
    />
  )
}
