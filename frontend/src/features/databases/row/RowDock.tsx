import { useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { useShell } from '@/features/shell/ShellContext'
import { cn } from '@/lib/cn'
import { useLayout } from '@/lib/layout'
import { databaseUndoScope, useDatabaseContext } from '../context'

const MIN_WIDTH = 380
const MAX_WIDTH = 820
const DEFAULT_WIDTH = 520

function bound(width: number) {
  return Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, Math.round(width)))
}

export function RowDock({ userId, children }: { userId: string; children: ReactNode }) {
  const { t } = useTranslation('databases')
  const { rowDockTarget, claimRowDock } = useShell()
  const { database } = useDatabaseContext()
  const storageKey = `syna:row-panel-width:${userId}`
  const layout = useLayout()
  const [width, setWidth] = useState(() => {
    try {
      const stored = Number(localStorage.getItem(storageKey))
      if (stored > 0 && Number.isFinite(stored)) return bound(stored)
    } catch {
      // The panel still works when browser storage is unavailable.
    }
    return DEFAULT_WIDTH
  })
  const [dragging, setDragging] = useState(false)
  const panel = useRef<HTMLElement>(null)
  const dragStart = useRef<{ x: number; width: number; next: number } | null>(null)
  const saveWidth = (next: number) => {
    try {
      localStorage.setItem(storageKey, String(next))
    } catch {
      // Keep the local width for this visit.
    }
  }

  useLayoutEffect(() => (layout === 'full' ? claimRowDock() : undefined), [claimRowDock, layout])
  useLayoutEffect(() => {
    panel.current?.focus({ preventScroll: true })
  }, [rowDockTarget])
  const dock = (
    <aside
      ref={panel}
      aria-label={t('row.open')}
      data-undo-scope={databaseUndoScope(database.id)}
      tabIndex={-1}
      className={cn(
        'paper flex min-h-0 min-w-0 flex-col outline-none anim-fade',
        // Without the room for both it lies over the table, and on a phone over everything.
        layout === 'full' && 'relative rounded-lg',
        layout === 'narrow' &&
          'fixed top-(--sheet-top) right-(--sheet-right) bottom-(--sheet-bottom) z-(--z-float) rounded-lg shadow-dialog',
        layout === 'phone' &&
          'fixed inset-0 z-(--z-float) pt-(--safe-top) pr-(--safe-right) pb-[max(var(--safe-bottom),var(--keyboard))] pl-(--safe-left)',
      )}
      style={
        layout === 'phone'
          ? undefined
          : {
              width,
              maxWidth:
                layout === 'narrow'
                  ? 'calc(100vw - var(--rail-width) - var(--shell-gap) * 3 - var(--safe-left) - var(--safe-right))'
                  : 'max(380px, calc(100vw - var(--app-sidebar, 0px) - var(--app-other-panel, 0px) - var(--shell-gap) * 4 - 15rem))',
            }
      }
    >
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label={t('row.panelWidth')}
        aria-valuemin={MIN_WIDTH}
        aria-valuemax={MAX_WIDTH}
        aria-valuenow={width}
        tabIndex={0}
        data-dragging={dragging || undefined}
        className="absolute inset-y-0 -left-(--shell-gap) z-10 w-[calc(var(--shell-gap)+var(--space-1))] touch-none cursor-col-resize phone:hidden after:absolute after:inset-y-3 after:left-1/2 after:w-0.5 after:rounded-full after:bg-secondary after:opacity-0 hover:after:opacity-100 focus-visible:after:opacity-100 data-[dragging]:after:opacity-100"
        onPointerDown={(event) => {
          if (event.button !== 0 || !panel.current) return
          event.preventDefault()
          event.currentTarget.setPointerCapture(event.pointerId)
          const current = panel.current.clientWidth || width
          dragStart.current = { x: event.clientX, width: current, next: width }
          setDragging(true)
        }}
        onPointerMove={(event) => {
          const start = dragStart.current
          if (!start) return
          start.next = bound(start.width + start.x - event.clientX)
          setWidth(start.next)
        }}
        onLostPointerCapture={() => {
          const start = dragStart.current
          if (!start) return
          dragStart.current = null
          setDragging(false)
          saveWidth(start.next)
        }}
        onKeyDown={(event) => {
          if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
          event.preventDefault()
          const current = panel.current?.clientWidth || width
          const next = bound(current + (event.key === 'ArrowLeft' ? 24 : -24))
          setWidth(next)
          saveWidth(next)
        }}
      />
      {children}
    </aside>
  )
  return rowDockTarget ? createPortal(dock, rowDockTarget) : dock
}
