import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import type { Row } from '../model/types'

type ReportRows = (order: number, rows: readonly Row[]) => () => void

export const RowNavigationContext = createContext<ReportRows | null>(null)
export const RevealRowContext = createContext<{ id: string; seek: boolean } | null>(null)
export const OpenRowContext = createContext<string | null>(null)

export function useReportRows(rows: readonly Row[], order = 0, ready = true) {
  const report = useContext(RowNavigationContext)
  useEffect(() => {
    if (ready) return report?.(order, rows)
  }, [report, order, rows, ready])
}

/** Collects the layout's readable rows in its display order, including offscreen table rows. */
export function useViewRowOrder() {
  const [sections, setSections] = useState<Map<symbol, { order: number; rows: readonly Row[] }>>(
    () => new Map(),
  )
  const reportRows = useCallback<ReportRows>((order, rows) => {
    const key = Symbol()
    setSections((previous) => new Map(previous).set(key, { order, rows }))
    return () => {
      setSections((previous) => {
        const next = new Map(previous)
        next.delete(key)
        return next
      })
    }
  }, [])
  const rowIds = useMemo(
    () => [
      ...new Set(
        [...sections.values()]
          .sort((a, b) => a.order - b.order)
          .flatMap(({ rows }) => rows.map((row) => row.id)),
      ),
    ],
    [sections],
  )
  const rowIdsRef = useRef(rowIds)
  useLayoutEffect(() => {
    rowIdsRef.current = rowIds
  }, [rowIds])
  return { reportRows, rowIds, rowIdsRef }
}

export interface RowOrigin {
  databaseId: string
  search: string
  rowIds: string[]
}

export interface RowPosition {
  index: number
  count: number
  previous: string | undefined
  next: string | undefined
}

export function rowPosition(ids: readonly string[], rowId: string): RowPosition {
  const index = ids.indexOf(rowId)
  return {
    index,
    count: ids.length,
    previous: index > 0 ? ids[index - 1] : undefined,
    next: index >= 0 ? ids[index + 1] : undefined,
  }
}

// The originating history entry has no row in its URL. Remember where to reveal on browser Back.
let lastVisit: { databaseId: string; search: string; rowId: string } | undefined

export function rememberRowVisit(origin: RowOrigin, rowId: string) {
  lastVisit = { databaseId: origin.databaseId, search: origin.search, rowId }
}

export function rowVisitedFrom(databaseId: string, search: string) {
  return lastVisit?.databaseId === databaseId && lastVisit.search === search
    ? lastVisit.rowId
    : undefined
}

function isRowEditing(target: EventTarget | null) {
  return (
    target instanceof Element &&
    Boolean(
      target.closest(
        'input, textarea, select, [contenteditable="true"], [contenteditable="plaintext-only"], [role="textbox"], [role="combobox"], [role="slider"], [role="menu"], [role="listbox"]',
      ),
    )
  )
}

export function leaveRowEditor(event: KeyboardEvent) {
  const target = event.target
  if (
    !(target instanceof HTMLElement) ||
    !target.closest('textarea, input, [contenteditable="true"], [contenteditable="plaintext-only"]')
  )
    return false
  const preview = target.closest<HTMLElement>('[data-row-peek]')
  if (!preview) return false
  event.preventDefault()
  target.blur()
  preview.focus({ preventScroll: true })
  return true
}

export function useRowKeys({
  active,
  step,
  close,
}: {
  active: boolean
  step?: (direction: -1 | 1) => void
  close?: () => void
}) {
  useEffect(() => {
    if (!active) return
    function onKeyDown(event: KeyboardEvent) {
      if (
        event.defaultPrevented ||
        event.isComposing ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        event.shiftKey
      )
        return
      // Open pickers and dialogs take precedence over the row underneath them.
      if (
        event.target instanceof Element &&
        event.target.closest('[role="dialog"]:not([data-row-dialog])')
      )
        return
      if (event.key === 'Escape' && close) {
        if (leaveRowEditor(event) || isRowEditing(event.target)) return
        event.preventDefault()
        close()
        return
      }
      if (isRowEditing(event.target)) return
      if (step && (event.key === 'ArrowUp' || event.key === 'ArrowDown')) {
        event.preventDefault()
        step(event.key === 'ArrowUp' ? -1 : 1)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [active, step, close])
}
