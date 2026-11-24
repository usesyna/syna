import {
  defaultRangeExtractor,
  measureElement,
  observeElementOffset,
  useVirtualizer,
} from '@tanstack/react-virtual'
import type { Range } from '@tanstack/react-virtual'
import { useCallback, useEffectEvent, useLayoutEffect, useRef, useState } from 'react'
import type { Row } from '../model/types'

const OVERSCAN = 10

/** Position a row window within a scroll container shared with headers and other sections. */
export function useVirtualRows<Body extends HTMLElement, Item extends HTMLElement = Body>({
  scroller,
  rows,
  rowHeight,
  keepIndex = -1,
  headerHeight = 0,
  layoutKey,
  positionKey,
}: {
  scroller: HTMLElement | null
  rows: readonly Row[]
  rowHeight: number
  keepIndex?: number
  headerHeight?: number
  layoutKey?: string
  positionKey?: number
}) {
  const bodyRef = useRef<Body>(null)
  const [margin, setScrollMargin] = useState<number>()
  const [visibility, setVisibility] = useState<{ scroller: HTMLElement; near: boolean }>()
  const scrollMargin = margin ?? 0
  const overscan = OVERSCAN * rowHeight
  const hasRows = rows.length > 0
  useLayoutEffect(() => {
    const body = bodyRef.current
    if (!scroller || !body || !hasRows) return
    const page = scroller === document.scrollingElement
    const measure = () => {
      const top = page ? 0 : scroller.getBoundingClientRect().top + scroller.clientTop
      const offset = body.getBoundingClientRect().top - top + scroller.scrollTop
      setScrollMargin((current) =>
        current === undefined || Math.abs(current - offset) > 0.5 ? offset : current,
      )
    }
    measure()
    // A section moves when preceding content grows, including other row windows.
    const observer = new ResizeObserver(measure)
    for (let element: HTMLElement | null = body; element; element = element.parentElement) {
      observer.observe(element)
      if (element.parentElement === scroller || element === scroller) break
    }
    if (scroller.firstElementChild) observer.observe(scroller.firstElementChild)
    const visibility =
      typeof IntersectionObserver === 'undefined'
        ? undefined
        : new IntersectionObserver(
            ([entry]) => {
              if (entry) setVisibility({ scroller, near: entry.isIntersecting })
            },
            { root: page ? null : scroller, rootMargin: `${overscan}px 0px` },
          )
    visibility?.observe(body)
    return () => {
      observer.disconnect()
      visibility?.disconnect()
    }
  }, [scroller, hasRows, overscan, positionKey])

  const getItemKey = useCallback((index: number) => rows[index]!.id, [rows])
  const rangeExtractor = useCallback(
    (range: Range) => {
      const indexes = defaultRangeExtractor(range)
      // Keep a focused or edited row mounted when it moves outside the viewport.
      if (keepIndex >= 0 && keepIndex < range.count && !indexes.includes(keepIndex)) {
        indexes.push(keepIndex)
        indexes.sort((a, b) => a - b)
      }
      return indexes
    },
    [keepIndex],
  )
  // eslint-disable-next-line react-hooks/incompatible-library -- the virtualizer updates the mounted range
  const virtualizer = useVirtualizer<HTMLElement, Item>({
    count: rows.length,
    getScrollElement: () => scroller,
    getItemKey,
    rangeExtractor,
    estimateSize: () => rowHeight,
    overscan: OVERSCAN,
    scrollMargin,
    scrollPaddingStart: headerHeight,
    observeElementRect: (instance, callback) => {
      const element = instance.scrollElement
      if (!element) return
      const measure = () => callback({ width: element.clientWidth, height: element.clientHeight })
      measure()
      const observer = new ResizeObserver(measure)
      observer.observe(element)
      if (element === document.scrollingElement) window.addEventListener('resize', measure)
      return () => {
        observer.disconnect()
        window.removeEventListener('resize', measure)
      }
    },
    observeElementOffset: (instance, callback) => {
      const element = instance.scrollElement
      if (!element) return
      const measure = () => callback(element.scrollTop, false)
      // Attaching another section to a shared scroller must preserve its scroll position.
      measure()
      if (element !== document.scrollingElement) return observeElementOffset(instance, callback)
      window.addEventListener('scroll', measure, { passive: true })
      return () => window.removeEventListener('scroll', measure)
    },
    measureElement: (element, entry, instance) =>
      measureElement(element, entry, instance) || rowHeight,
  })
  // A committed wrap or column width change invalidates unmounted row measurements.
  const indexOfRow = useEffectEvent((id: string, index: number) =>
    rows[index]?.id === id ? index : rows.findIndex((row) => row.id === id),
  )
  useLayoutEffect(() => {
    const body = bodyRef.current
    if (!body || !scroller || layoutKey === undefined) return
    const viewportTop = scroller.scrollTop + headerHeight
    const first = virtualizer.getVirtualItemForOffset(viewportTop)
    const anchorIndex =
      first &&
      typeof first.key === 'string' &&
      first.start <= viewportTop &&
      viewportTop < first.end
        ? indexOfRow(first.key, first.index)
        : -1

    const measured = Array.from(body.querySelectorAll<HTMLElement>('[data-index]'), (row) => ({
      index: Number(row.dataset.index),
      size: row.offsetHeight || rowHeight,
    }))
    // Apply the current measurements together and restore the anchor once.
    const adjust = virtualizer.shouldAdjustScrollPositionOnItemSizeChange
    virtualizer.shouldAdjustScrollPositionOnItemSizeChange = () => false
    virtualizer.measure()
    virtualizer.getTotalSize()
    for (const { index, size } of measured) virtualizer.resizeItem(index, size)
    virtualizer.shouldAdjustScrollPositionOnItemSizeChange = adjust

    if (first && anchorIndex >= 0) {
      body.style.height = `${virtualizer.getTotalSize()}px`
      const anchor = virtualizer.measurementsCache[anchorIndex]
      if (anchor) {
        const inset = Math.min(viewportTop - first.start, anchor.size - 1)
        virtualizer.scrollToOffset(anchor.start + inset - headerHeight)
      }
    }
  }, [layoutKey, rowHeight, headerHeight, scroller, virtualizer])

  const height = virtualizer.getTotalSize()
  const items = virtualizer.getVirtualItems()
  const viewportTop = virtualizer.scrollOffset ?? 0
  const viewportHeight = virtualizer.scrollRect?.height ?? 0
  const inRange =
    (visibility?.scroller === scroller ? visibility.near : undefined) ??
    (viewportTop < scrollMargin + height + overscan &&
      viewportTop + viewportHeight + overscan > scrollMargin)
  return {
    bodyRef,
    virtualizer,
    items:
      margin !== undefined && inRange ? items : items.filter((item) => item.index === keepIndex),
    height,
    scrollMargin,
  }
}
