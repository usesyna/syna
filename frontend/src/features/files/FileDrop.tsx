import { Upload } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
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

/** Covers the area a file is about to be dropped on, so the drop has an obvious target. */
export function DropOverlay({ visible, title, hint, className }: DropOverlayProps) {
  return (
    <div
      aria-hidden={!visible}
      className={cn(
        'pointer-events-none absolute inset-0 z-30 grid place-items-center p-4',
        'transition-opacity duration-(--duration-fast) ease-out motion-reduce:transition-none',
        visible ? 'opacity-100' : 'opacity-0',
        className,
      )}
    >
      <div className="absolute inset-3 rounded-lg border-2 border-dashed border-secondary bg-secondary-soft sm:inset-4" />
      <div className="relative grid max-w-80 justify-items-center gap-2 text-center">
        <span className="grid size-12 place-items-center rounded-full bg-secondary text-on-secondary">
          <Upload aria-hidden />
        </span>
        <p className="font-display text-xl leading-snug font-semibold tracking-heading text-fg">
          {title}
        </p>
        <p className="text-sm text-fg-muted">{hint}</p>
      </div>
    </div>
  )
}
