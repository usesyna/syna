import { Dialog as DialogPrimitive } from 'radix-ui'
import { useLayoutEffect } from 'react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { cn } from '@/lib/cn'
import { useShell } from './ShellContext'

/** The flat veil behind modal glass: fades in, never blurred. */
export const veilClasses =
  'veil fixed inset-0 z-(--z-modal) data-[state=open]:anim-fade data-[state=closed]:anim-fade-out'

/** A panel floating over the sheet from the right edge, between phone and docked widths. */
export const overlaySheetClasses = cn(
  'glass-modal fixed inset-y-(--shell-gap) right-(--shell-gap) z-(--z-modal) flex w-(--panel-width) max-w-[calc(100vw-2*var(--shell-gap))] flex-col overflow-y-auto rounded-xl outline-none',
  'data-[state=open]:anim-sheet-right data-[state=closed]:anim-sheet-right-out',
)

/** On a phone a panel rises as a sheet over the page, with a grabber on top. */
export const phoneSheetClasses = cn(
  'glass-modal fixed inset-x-(--shell-gap) top-18 bottom-(--shell-gap) z-(--z-modal) flex flex-col overflow-y-auto rounded-xl pt-2 outline-none',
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

  if (docked) {
    if (!open || !dockTarget) return null
    return createPortal(
      <aside
        aria-label={label}
        className={cn(
          'glass-chrome flex min-h-0 min-w-0 flex-col overflow-y-auto rounded-lg anim-fade',
          className,
        )}
      >
        {children}
      </aside>,
      dockTarget,
    )
  }

  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={veilClasses} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className={cn(panelMode === 'sheet' ? phoneSheetClasses : overlaySheetClasses, className)}
        >
          <DialogPrimitive.Title className="sr-only">{label}</DialogPrimitive.Title>
          {children}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}
