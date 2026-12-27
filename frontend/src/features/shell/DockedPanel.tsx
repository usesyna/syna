import { Dialog as DialogPrimitive } from 'radix-ui'
import { useLayoutEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { veilClasses } from '@/components/ui/Dialog'
import { cn } from '@/lib/cn'
import { useKept } from '@/lib/useKept'
import { useShell } from './ShellContext'
import { ModalLayer, useLayersAbove } from '@/components/ui/layer'

export { veilClasses }

/** A panel floating over the sheet from the right edge, between phone and docked widths. */
export const overlaySheetClasses = cn(
  'glass-modal fixed top-(--sheet-top) right-(--sheet-right) bottom-(--sheet-bottom) z-(--z-modal) flex w-(--panel-width) max-w-[calc(100vw-2*var(--shell-gap))] flex-col overflow-y-auto rounded-xl outline-none',
  'data-[state=open]:anim-sheet-right data-[state=closed]:anim-sheet-right-out',
)

/** On a phone a panel rises as a sheet over the page, with a grabber on top. */
export const phoneSheetClasses = cn(
  'glass-modal fixed top-[max(--spacing(18),var(--sheet-top))] right-(--sheet-right) bottom-(--sheet-bottom) left-(--sheet-left) z-(--z-modal) flex flex-col overflow-y-auto rounded-xl pt-2 outline-none',
  'before:absolute before:top-1.5 before:left-1/2 before:h-1 before:w-9 before:-translate-x-1/2 before:rounded-full before:bg-border-control',
  'data-[state=open]:anim-sheet-up data-[state=closed]:anim-sheet-up-out',
)

interface DockedPanelProps {
  /** Accessible name of the panel, such as "Memory" or "Ask Syna". */
  label: string
  open: boolean
  /** Called with false when the person dismisses the floating or phone form. */
  onOpenChange: (open: boolean) => void
  children: ReactNode
  className?: string
}

/**
 * A panel beside the page, such as a memory, an answer or a comment thread.
 * On wide screens it docks into the shell as a glass pane next to the sheet;
 * narrower, it floats over the sheet from the right, and on a phone it rises
 * from the bottom. Its own content scrolls; text people read inside it goes on
 * a paper inset.
 */
export function DockedPanel({ label, open, onOpenChange, children, className }: DockedPanelProps) {
  const { panelMode, dockTarget, claimDock } = useShell()
  const docked = panelMode === 'docked'

  useLayoutEffect(() => {
    if (open && docked) return claimDock()
  }, [open, docked, claimDock])

  // A dialog opened from the docked panel stays above it: the panel takes the page only after.
  const { covered, watch } = useLayersAbove()
  const [wasDocked, setWasDocked] = useState(docked)
  const waits = !docked && wasDocked && covered
  if (wasDocked !== docked && !waits) setWasDocked(docked)

  // The same content in each form: going from one to another it stays mounted.
  const { kept, place, holds } = useKept(
    <ModalLayer modal={!docked}>{watch(children)}</ModalLayer>,
    open,
  )
  const slot = <div ref={place} className="contents" />

  if (docked) {
    if (!open || !dockTarget) return null
    return (
      <>
        {kept}
        {createPortal(
          <aside
            aria-label={label}
            className={cn(
              'glass-chrome flex min-h-0 min-w-0 flex-col overflow-y-auto rounded-lg anim-fade',
              className,
            )}
          >
            {slot}
          </aside>,
          dockTarget,
        )}
      </>
    )
  }

  if (waits && open) {
    return (
      <>
        {kept}
        {createPortal(
          <aside
            aria-label={label}
            inert
            className={cn(
              panelMode === 'sheet' ? phoneSheetClasses : overlaySheetClasses,
              className,
              'z-(--z-float)',
            )}
          >
            {slot}
          </aside>,
          document.body,
        )}
      </>
    )
  }

  return (
    <>
      {kept}
      <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className={veilClasses} />
          <DialogPrimitive.Content
            aria-describedby={undefined}
            className={cn(
              panelMode === 'sheet' ? phoneSheetClasses : overlaySheetClasses,
              className,
            )}
            onInteractOutside={(event) => {
              if (holds(event.detail.originalEvent.target)) event.preventDefault()
            }}
          >
            <DialogPrimitive.Title className="sr-only">{label}</DialogPrimitive.Title>
            {slot}
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
    </>
  )
}
