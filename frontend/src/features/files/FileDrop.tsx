import { Upload } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { cn } from '@/lib/cn'

export interface Dropped {
  files: File[]
  /** Folders in the drop: the browser gives no files for them. */
  folders: number
}

function carriesFiles(event: DragEvent): boolean {
  return Array.from(event.dataTransfer?.types ?? []).includes('Files')
}

/** The files of a drop, with folders counted apart. */
export function filesOf(transfer: DataTransfer): Dropped {
  const files: File[] = []
  let folders = 0
  const items = Array.from(transfer.items ?? [])
  if (items.length === 0) return { files: Array.from(transfer.files), folders: 0 }
  for (const item of items) {
    if (item.kind !== 'file') continue
    if (item.webkitGetAsEntry?.()?.isDirectory) {
      folders += 1
      continue
    }
    const file = item.getAsFile()
    if (file) files.push(file)
  }
  return { files, folders }
}

interface FileDragOptions {
  /** Called with what was dropped anywhere in the window. */
  onDrop: (dropped: Dropped) => void
  /** Off, a drag over the window does what the browser does. */
  enabled?: boolean
}

/**
 * True from the moment a file enters the window until it leaves or is dropped.
 * The whole window takes the drop, so that missing the target never opens the
 * file in the tab.
 */
export function useFileDrag({ onDrop, enabled = true }: FileDragOptions): boolean {
  const [dragging, setDragging] = useState(false)
  const latest = useRef(onDrop)
  useEffect(() => {
    latest.current = onDrop
  })

  useEffect(() => {
    if (!enabled) return
    // Enter and leave fire for every element crossed: count them.
    let depth = 0
    const reset = () => {
      depth = 0
      setDragging(false)
    }
    const onEnter = (event: DragEvent) => {
      if (!carriesFiles(event)) return
      depth += 1
      setDragging(true)
    }
    const onOver = (event: DragEvent) => {
      if (!carriesFiles(event)) return
      event.preventDefault()
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy'
    }
    const onLeave = (event: DragEvent) => {
      if (!carriesFiles(event)) return
      depth = Math.max(0, depth - 1)
      // Leaving the window altogether has no element to go to.
      if (depth === 0 || event.relatedTarget === null) reset()
    }
    const onDropEvent = (event: DragEvent) => {
      if (!carriesFiles(event)) return
      event.preventDefault()
      reset()
      if (event.dataTransfer) latest.current(filesOf(event.dataTransfer))
    }
    window.addEventListener('dragenter', onEnter)
    window.addEventListener('dragover', onOver)
    window.addEventListener('dragleave', onLeave)
    window.addEventListener('drop', onDropEvent)
    window.addEventListener('dragend', reset)
    return () => {
      window.removeEventListener('dragenter', onEnter)
      window.removeEventListener('dragover', onOver)
      window.removeEventListener('dragleave', onLeave)
      window.removeEventListener('drop', onDropEvent)
      window.removeEventListener('dragend', reset)
      setDragging(false)
    }
  }, [enabled])

  return dragging
}

interface DropOverlayProps {
  visible: boolean
  title: ReactNode
  hint: ReactNode
  className?: string
}

/**
 * Over the whole window while a file is dragged in, so the drop has an obvious
 * target: the flat veil, and one glass card that says what happens next. It
 * never takes the pointer, so the window itself receives the drop.
 */
export function DropOverlay({ visible, title, hint, className }: DropOverlayProps) {
  if (!visible) return null
  return createPortal(
    <div
      className={cn(
        'veil pointer-events-none fixed inset-0 z-(--z-modal) grid place-items-center p-4 anim-fade',
        className,
      )}
    >
      <div className="glass w-full max-w-96 rounded-xl p-2 anim-pop">
        <div className="grid justify-items-center gap-1.5 rounded-lg border-[1.5px] border-dashed border-secondary bg-glass-accent px-6 py-10 text-center">
          <span className="mb-1.5 grid size-11 place-items-center rounded-full bg-secondary text-on-secondary shadow-control">
            <Upload aria-hidden />
          </span>
          <p className="font-display text-xl leading-snug font-semibold tracking-heading text-fg">
            {title}
          </p>
          <p className="max-w-72 text-sm text-fg-muted">{hint}</p>
        </div>
      </div>
    </div>,
    document.body,
  )
}
