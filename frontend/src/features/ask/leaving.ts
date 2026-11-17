import { useEffect, useState } from 'react'
import type { AskSource } from './api'

/** As long as the slow motion token, so a row is gone when its fold ends. */
export const LEAVE_MS = 220

export interface SourceRowState {
  source: AskSource
  leaving: boolean
}

/**
 * The rows to show: the sources, plus for a moment the ones that just left.
 * When an answer is done only the cited sources stay; the others fold away
 * in place instead of snapping the list shorter.
 */
export function useLeavingRows(sources: AskSource[]) {
  const [rows, setRows] = useState<SourceRowState[]>(() =>
    sources.map((source) => ({ source, leaving: false })),
  )
  const [previous, setPrevious] = useState(sources)
  if (sources !== previous) {
    setPrevious(sources)
    const numbers = new Set(sources.map((source) => source.number))
    const gone = rows.filter((row) => row.source.number !== null && !numbers.has(row.source.number))
    const next = sources.map((source) => ({ source, leaving: false }))
    if (gone.length) {
      next.push(...gone.map((row) => ({ source: row.source, leaving: true })))
      // In number order, so a leaving row folds where it was.
      next.sort((a, b) => (a.source.number ?? Infinity) - (b.source.number ?? Infinity))
    }
    setRows(next)
  }
  const anyLeaving = rows.some((row) => row.leaving)
  useEffect(() => {
    if (!anyLeaving) return
    const timer = window.setTimeout(
      () => setRows((current) => current.filter((row) => !row.leaving)),
      LEAVE_MS,
    )
    return () => window.clearTimeout(timer)
  }, [anyLeaving])
  return rows
}
