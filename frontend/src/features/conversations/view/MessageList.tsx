import { useVirtualizer } from '@tanstack/react-virtual'
import { ArrowDown } from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, MutableRefObject, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Skeleton } from '@/components/ui/Skeleton'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { mayAskSyna } from '../composer/syna'
import { setReading } from '../events'
import { MessageRow } from '../message/MessageRow'
import { onScreen } from '@/lib/frame'
import { CatchUp, WORTH_SUMMING_UP } from './CatchUp'
import { DayMenu } from './DayMenu'
import type { Place } from './DayMenu'
import type { RowContext } from '../message/MessageRow'
import { dayKey, dayLabel } from '../time'
import type { Timeline } from '../timeline'
import { buildRows } from './rows'
import type { Join, Row } from './rows'

// Where a conversation was left, to come back to the same place.
const positions = new Map<string, { key: string; delta: number } | 'bottom'>()

// How close to an edge counts as being there.
const EDGE_PX = 48
const LOAD_AHEAD_PX = 600

function estimate(row: Row | undefined): number {
  switch (row?.kind) {
    case 'message':
      return row.grouped ? 30 : 64
    case 'day':
    case 'new':
      return 40
    case 'joined':
      return 30
    case 'older':
      return 96
    default:
      return 160
  }
}

interface MessageListProps {
  conversationId: string
  timeline: Timeline
  context: RowContext
  /** Messages after this sequence are marked as new; null: none. */
  unreadAfter: number | null | Record<string, number | null>
  joins: Join[]
  loadOlder: (beforePrepend: () => void) => Promise<void>
  loadNewer: () => Promise<void>
  loadLatest: () => Promise<void>
  /** A message to bring into view and highlight, from a link. */
  target: string | null
  onTargetShown: () => void
  /** The beginning of the conversation: what it is for. */
  start: ReactNode
  /** Under the newest message: who is typing. */
  footer?: ReactNode
  /** Room left under the list for the composer floating over it. */
  bottomInset: number
  /** The list is read up to its newest message. */
  /** False while another tab covers the messages: nothing is read then. */
  active?: boolean
  onReadToEnd: () => void
  onLeaveEnd: () => void
  /** Opens the history at another day, or at its beginning. */
  onJumpTo: (place: Date | 'start') => void
  /** Escape from a message goes back to writing. */
  onEscape: () => void
  /** Filled with a way to start editing a message, for ↑ in the composer. */
  editRef?: MutableRefObject<((messageId: string) => void) | null>
  label: string
}

export function MessageList({
  conversationId,
  timeline,
  context,
  unreadAfter,
  joins,
  loadOlder,
  loadNewer,
  loadLatest,
  target,
  onTargetShown,
  start,
  footer,
  bottomInset,
  active = true,
  onReadToEnd,
  onLeaveEnd,
  onJumpTo,
  onEscape,
  editRef,
  label,
}: MessageListProps) {
  const { t, i18n } = useTranslation('conversations')
  const scrollRef = useRef<HTMLDivElement>(null)
  const contentRef = useRef<HTMLDivElement>(null)
  const atBottom = useRef(true)
  const lastTop = useRef(0)
  const settled = useRef(() => {})
  const [showLatest, setShowLatest] = useState(false)
  // The last message read while at the end: what comes after it is counted as new.
  const [seenKey, setSeenKey] = useState<string | null>(null)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [highlight, setHighlight] = useState<string | null>(null)
  const anchor = useRef<{ key: string; delta: number } | null>(null)
  const loadingOlder = useRef(false)
  const ready = useRef(false)
  // Opened at the first unread message: the way to the latest stays offered until it is reached.
  const keepLatest = useRef(false)

  const rows = useMemo(
    () =>
      buildRows(timeline.items, {
        complete: !timeline.hasOlder,
        unreadAfter,
        me: context.people.me,
        joins,
        dayOf: dayKey,
      }),
    [timeline.items, timeline.hasOlder, unreadAfter, context.people.me, joins],
  )

  // eslint-disable-next-line react-hooks/incompatible-library -- the list re-renders on scroll anyway
  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: (index) => estimate(rows[index]),
    getItemKey: (index) => rows[index]?.key ?? index,
    overscan: 10,
  })

  // A row by its key, or a message by its id (a message sent from here keeps another key).
  const indexOf = useCallback(
    (key: string) =>
      rows.findIndex(
        (row) => row.key === key || (row.kind === 'message' && row.message.id === key),
      ),
    [rows],
  )

  useEffect(() => {
    if (!editRef) return
    editRef.current = (messageId) => {
      const index = indexOf(messageId)
      if (index === -1) return
      setEditingId(messageId)
      virtualizer.scrollToIndex(index, { align: 'auto' })
    }
    return () => {
      editRef.current = null
    }
  }, [editRef, indexOf, virtualizer])

  const scrollToBottom = useCallback(() => {
    const element = scrollRef.current
    if (!element) return
    element.scrollTop = element.scrollHeight
    requestAnimationFrame(() => {
      if (atBottom.current) element.scrollTop = element.scrollHeight
    })
  }, [])

  /**
   * Brings a row into view, again over a few frames while the rows around it
   * are measured and their heights settle.
   */
  const scrollToRow = useCallback(
    (key: string, align: 'start' | 'center') => {
      let frames = 4
      const step = () => {
        const element = scrollRef.current
        const index = indexOf(key)
        const item = virtualizer.measurementsCache[index]
        if (!element || !item) return
        const offset =
          align === 'center' ? item.start - (element.clientHeight - item.size) / 2 : item.start - 16
        element.scrollTop = Math.max(0, offset)
        if (--frames > 0) requestAnimationFrame(step)
        // Where the list stands now: at its end when everything fits.
        else settled.current()
      }
      step()
    },
    [indexOf, virtualizer],
  )

  /** The first row in view and how far it sits from the top, to keep it in place. */
  const rowsRef = useRef(rows)
  useLayoutEffect(() => {
    rowsRef.current = rows
  }, [rows])
  const captureAnchor = useCallback(() => {
    const element = scrollRef.current
    const content = contentRef.current
    if (!element || !content) return null
    // Read from the page itself: what the person sees is what stays put.
    const { top, bottom } = element.getBoundingClientRect()
    let fallback: { key: string; delta: number } | null = null
    for (const child of Array.from(content.children) as HTMLElement[]) {
      const box = child.getBoundingClientRect()
      if (box.bottom <= top + 1) continue
      if (box.top >= bottom) break
      const row = rowsRef.current[Number(child.dataset.index)]
      // The rows at the very top give way to the older messages: hold on to a message.
      if (!row || row.kind === 'older' || row.kind === 'start') continue
      if (row.kind === 'message') return { key: row.key, delta: box.top - top }
      // A day heading moves up when older messages of that day arrive.
      fallback ??= { key: row.key, delta: box.top - top }
    }
    return fallback
  }, [])

  const pinned = useRef<{ key: string; delta: number; until: number } | null>(null)
  /** Puts the pinned row back where it was seen; false once there is nothing to hold. */
  const correct = useCallback(() => {
    const saved = pinned.current
    const element = scrollRef.current
    if (!saved || !element) return false
    if (performance.now() > saved.until) {
      pinned.current = null
      return false
    }
    const position = rowsRef.current.findIndex((row) => row.key === saved.key)
    const node = contentRef.current?.querySelector<HTMLElement>(`[data-index="${position}"]`)
    if (node) {
      const drift =
        node.getBoundingClientRect().top - element.getBoundingClientRect().top - saved.delta
      if (Math.abs(drift) > 0.5) element.scrollTop += drift
    }
    return true
  }, [])
  // After every render, before the browser paints it.
  useLayoutEffect(() => {
    correct()
  })
  // The person takes over as soon as they scroll themselves.
  const release = useCallback(() => {
    pinned.current = null
  }, [])

  const restoreAnchor = useCallback(
    (saved: { key: string; delta: number }) => {
      const index = indexOf(saved.key)
      if (index === -1) return false
      const start = virtualizer.measurementsCache[index]?.start
      if (start === undefined) return false
      virtualizer.scrollToOffset(start - saved.delta)
      // Rows around it are measured over the next renders: keep it exactly where it was seen.
      pinned.current = { ...saved, until: performance.now() + 800 }
      const hold = () => {
        if (correct()) requestAnimationFrame(hold)
      }
      requestAnimationFrame(hold)
      return true
    },
    [indexOf, virtualizer, correct],
  )

  // The first position: a linked message, where the person left, the first unread, or the end.
  useLayoutEffect(() => {
    if (ready.current || !rows.length) return
    if (target && indexOf(target) === -1) return
    ready.current = true
    const saved = positions.get(conversationId)
    if (target) {
      scrollToRow(target, 'center')
      setHighlight(target)
      atBottom.current = false
    } else if (saved && saved !== 'bottom' && restoreAnchor(saved)) {
      atBottom.current = false
    } else if (!saved && indexOf('new') > 0) {
      scrollToRow('new', 'start')
      keepLatest.current = true
      atBottom.current = false
    } else {
      atBottom.current = true
      scrollToBottom()
    }
    // Once per conversation, when its first rows are there.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, target])

  // A later link to another message of the same conversation.
  useEffect(() => {
    if (!ready.current || !target) return
    const index = indexOf(target)
    if (index === -1) return
    atBottom.current = false
    scrollToRow(target, 'center')
    setHighlight(target)
  }, [target, indexOf, scrollToRow])

  useEffect(() => {
    if (!highlight) return
    const timer = setTimeout(() => setHighlight(null), 2400)
    return () => clearTimeout(timer)
  }, [highlight])

  // Remember the place when leaving the conversation, while its rows are still on the page.
  useLayoutEffect(
    () => () => {
      positions.set(conversationId, atBottom.current ? 'bottom' : (captureAnchor() ?? 'bottom'))
      setReading(conversationId, false)
    },
    [conversationId, captureAnchor],
  )

  // Older messages were added above: the rows in view stay where they were.
  const firstKey = rows.find((row) => row.kind === 'message')?.key
  useLayoutEffect(() => {
    const saved = anchor.current
    if (!saved) return
    anchor.current = null
    restoreAnchor(saved)
  }, [firstKey, timeline.hasOlder, restoreAnchor])

  // Newer messages at the end, or a composer that grows over it: follow them while at the end.
  const lastKey = rows.at(-1)?.key
  useLayoutEffect(() => {
    if (ready.current && atBottom.current) scrollToBottom()
  }, [lastKey, bottomInset, scrollToBottom])

  // Heights settle as rows are measured and pictures load, and a keyboard takes part of the
  // list: stay at the end if there.
  useEffect(() => {
    const content = contentRef.current
    if (!content) return
    let frame = 0
    const observer = new ResizeObserver(() => {
      // In the next frame: changing the scroll inside the callback would loop.
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        const element = scrollRef.current
        if (element && atBottom.current && ready.current) element.scrollTop = element.scrollHeight
      })
    })
    observer.observe(content)
    if (scrollRef.current) observer.observe(scrollRef.current)
    return () => {
      observer.disconnect()
      cancelAnimationFrame(frame)
    }
  }, [])

  const readIfAtEnd = useCallback(() => {
    const reading = active && atBottom.current && !timeline.hasNewer && onScreen()
    setReading(conversationId, reading && document.hasFocus())
    if (!reading) return
    onReadToEnd()
    setSeenKey(rows.at(-1)?.key ?? null)
  }, [active, conversationId, timeline.hasNewer, onReadToEnd, rows])

  const onScroll = useCallback(() => {
    const element = scrollRef.current
    if (!element) return
    const distance = element.scrollHeight - element.scrollTop - element.clientHeight
    // Rows growing under the person do not move them away from the end; scrolling up does.
    const up = element.scrollTop < lastTop.current - 1
    lastTop.current = element.scrollTop
    if (up || distance < EDGE_PX) atBottom.current = distance < EDGE_PX
    if (up && !atBottom.current) onLeaveEnd()
    if (distance < EDGE_PX) keepLatest.current = false
    setShowLatest(distance > element.clientHeight || timeline.hasNewer || keepLatest.current)
    if (element.scrollTop < LOAD_AHEAD_PX && timeline.hasOlder && !loadingOlder.current) {
      loadingOlder.current = true
      // Use the rows the reader is looking at when the response arrives.
      void loadOlder(() => {
        anchor.current = captureAnchor()
      })
        .catch(() => {})
        .finally(() => {
          loadingOlder.current = false
        })
    }
    if (distance < LOAD_AHEAD_PX && timeline.hasNewer) void loadNewer()
    readIfAtEnd()
  }, [
    timeline.hasOlder,
    timeline.hasNewer,
    captureAnchor,
    loadOlder,
    loadNewer,
    onLeaveEnd,
    readIfAtEnd,
  ])

  useEffect(() => {
    settled.current = onScroll
  })

  useEffect(() => {
    readIfAtEnd()
    const onFocus = () => readIfAtEnd()
    window.addEventListener('focus', onFocus)
    document.addEventListener('visibilitychange', onFocus)
    return () => {
      window.removeEventListener('focus', onFocus)
      document.removeEventListener('visibilitychange', onFocus)
    }
  }, [readIfAtEnd, lastKey])

  function jumpTo(place: Place) {
    if (place === 'latest') void jumpToLatest()
    else onJumpTo(place)
  }

  async function jumpToLatest() {
    onLeaveEnd()
    if (timeline.hasNewer) await loadLatest()
    atBottom.current = true
    keepLatest.current = false
    setShowLatest(false)
    scrollToBottom()
  }

  // Arrows move between messages; Escape goes back to the composer.
  function onKeyDown(event: KeyboardEvent) {
    const current = (event.target as HTMLElement).closest('article[data-message-id]')
    if (!current) return
    if (event.key === 'Escape') {
      event.preventDefault()
      onEscape()
      return
    }
    if (event.altKey || (event.key !== 'ArrowUp' && event.key !== 'ArrowDown')) return
    if (event.target !== current) return
    const all = Array.from(
      scrollRef.current?.querySelectorAll<HTMLElement>('article[data-message-id]') ?? [],
    )
    const next = all[all.indexOf(current as HTMLElement) + (event.key === 'ArrowUp' ? -1 : 1)]
    if (next) {
      event.preventDefault()
      next.focus()
      next.scrollIntoView({ block: 'nearest' })
    }
  }

  const items = virtualizer.getVirtualItems()
  // The day of the first row in view, while its own heading is above the view.
  const top = virtualizer.scrollOffset ?? 0
  const first = items.find((item) => item.end > top + 12)
  const dayAt = first
    ? rows.findLastIndex((row, at) => at <= first.index && row.kind === 'day')
    : -1
  const dayRow = rows[dayAt]
  const floatingDay =
    dayRow?.kind === 'day' && (virtualizer.measurementsCache[dayAt]?.start ?? top) < top - 4
      ? dayRow
      : null
  const newFrom = seenKey === null ? indexOf('new') : indexOf(seenKey)
  const newCount =
    showLatest && newFrom !== -1 && !timeline.hasNewer
      ? rows
          .slice(newFrom + 1)
          .filter((row) => row.kind === 'message' && row.message.author_id !== context.people.me)
          .length
      : 0
  const lastMessageKey = [...rows].reverse().find((row) => row.kind === 'message')?.key
  useLayoutEffect(() => {
    if (
      target &&
      highlight === target &&
      contentRef.current?.querySelector(`[data-message-id="${target}"]`)
    ) {
      onTargetShown()
    }
  }, [highlight, items, onTargetShown, target])

  return (
    <div className="relative min-h-0 flex-1">
      <div
        ref={scrollRef}
        onScroll={onScroll}
        onKeyDown={(event) => {
          release()
          onKeyDown(event)
        }}
        onWheel={release}
        onTouchMove={release}
        className="h-full overflow-y-auto overscroll-contain [overflow-anchor:none]"
      >
        <div
          ref={contentRef}
          role="log"
          aria-label={label}
          aria-live="off"
          className="relative"
          style={{ height: virtualizer.getTotalSize() }}
        >
          {items.map((item) => {
            const row = rows[item.index]!
            return (
              <div
                key={item.key}
                data-index={item.index}
                ref={virtualizer.measureElement}
                className="absolute inset-x-0 top-0"
                style={{ transform: `translateY(${item.start}px)` }}
              >
                <RowView
                  row={row}
                  context={context}
                  start={start}
                  editing={row.kind === 'message' && editingId === row.message.id}
                  onEditingChange={(editing) =>
                    setEditingId(editing && row.kind === 'message' ? row.message.id : null)
                  }
                  highlighted={row.kind === 'message' && highlight === row.message.id}
                  tabStop={row.key === lastMessageKey}
                  language={i18n.language}
                  onJump={jumpTo}
                  conversationId={conversationId}
                />
              </div>
            )
          })}
        </div>
        <div>{footer}</div>
        <div aria-hidden style={{ height: bottomInset }} />
      </div>
      {floatingDay ? (
        <div className="pointer-events-none absolute inset-x-0 top-2 z-1 flex justify-center">
          <DayMenu
            label={dayLabel(floatingDay.date, i18n.language, t)}
            onJump={jumpTo}
            className="pointer-events-auto shadow-pop"
          />
        </div>
      ) : null}
      {showLatest ? (
        <div
          className="pointer-events-none absolute inset-x-0 flex justify-center"
          style={{ bottom: bottomInset + 8 }}
        >
          <button
            type="button"
            onClick={() => void jumpToLatest()}
            className="press pointer-events-auto inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-full bg-raised px-3.5 text-sm font-medium text-fg shadow-pop ring-1 ring-border-strong transition-colors duration-(--duration-fast) hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none"
          >
            <ArrowDown aria-hidden className="size-3.5 text-fg-subtle" />
            {newCount ? t('list.newCount', { count: newCount }) : t('list.jumpToLatest')}
          </button>
        </div>
      ) : null}
    </div>
  )
}

function RowView({
  row,
  context,
  start,
  editing,
  onEditingChange,
  highlighted,
  tabStop,
  language,
  onJump,
  conversationId,
}: {
  row: Row
  context: RowContext
  start: ReactNode
  editing: boolean
  onEditingChange: (editing: boolean) => void
  highlighted: boolean
  tabStop: boolean
  language: string
  onJump: (place: Place) => void
  conversationId: string
}) {
  const { t } = useTranslation('conversations')
  const askable = mayAskSyna(useCurrentWorkspace(), false)
  switch (row.kind) {
    case 'start':
      return <div className="px-4 pt-10 pb-4 sm:px-5">{start}</div>
    case 'older':
      return (
        <div aria-hidden className="grid gap-3 px-4 pt-6 pb-4 sm:px-5">
          <div className="flex gap-3">
            <Skeleton className="size-9 rounded-full" />
            <div className="grid flex-1 gap-2">
              <Skeleton className="w-40" />
              <Skeleton className="w-3/4" />
            </div>
          </div>
        </div>
      )
    case 'day':
      return (
        <div
          role="separator"
          aria-label={dayLabel(row.date, language, t)}
          className="flex items-center gap-2 px-4 py-2 before:h-px before:flex-1 before:bg-border after:h-px after:flex-1 after:bg-border sm:px-5"
        >
          <DayMenu label={dayLabel(row.date, language, t)} onJump={onJump} />
        </div>
      )
    case 'new':
      return (
        <div className="px-4 sm:px-5">
          <div
            role="separator"
            aria-label={t('list.newMessages')}
            className="flex items-center gap-2 py-1.5 text-xs font-semibold text-accent-text before:h-px before:flex-1 before:bg-accent/60"
          >
            {t('list.new')}
          </div>
          {row.count >= WORTH_SUMMING_UP && askable ? (
            <div className="pb-1 pl-12">
              <CatchUp anchor={conversationId} since={row.since} linkTo={context.linkTo} />
            </div>
          ) : null}
        </div>
      )
    case 'joined': {
      const names = row.userIds.map((id) => context.people.name(id) ?? t('people.someone'))
      return (
        <p className="py-1 pr-4 pl-16 text-sm text-fg-subtle sm:pr-5 sm:pl-17">
          {names.length > 3
            ? t('list.joinedMany', { names: names.slice(0, 2).join(', '), count: names.length - 2 })
            : t('list.joined', { names: names.join(', '), count: names.length })}
        </p>
      )
    }
    case 'message':
      return (
        <MessageRow
          message={row.message}
          grouped={row.grouped}
          context={context}
          editing={editing}
          onEditingChange={onEditingChange}
          highlighted={highlighted}
          tabStop={tabStop}
        />
      )
  }
}

/** The list while the first messages load: the shape of a conversation, nothing more. */
export function MessageListSkeleton() {
  return (
    <div aria-hidden className="flex min-h-0 flex-1 flex-col justify-end pb-32">
      <div className="grid gap-5 px-4 sm:px-5">
        {[0.66, 0.4, 0.8, 0.55].map((width, index) => (
          <div key={index} className="flex gap-3">
            <Skeleton className="size-9 shrink-0 rounded-full" />
            <div className="grid flex-1 gap-2">
              <Skeleton className="w-32" />
              <Skeleton style={{ width: `${width * 100}%` }} />
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
