import { useState } from 'react'
import type { DragEvent } from 'react'
import { cn } from '@/lib/cn'
import type { OrderKind, Placement } from './layout'

/*
 * Reordering the sidebar by dragging, with the browser's own drag and drop, as
 * the page tree does. What is being dragged decides who answers: a page dragged
 * over a project is the page tree's business, a project dragged over a project
 * is ours. Entries only move within their own list (`scope`): tools among
 * tools, a channel among the channels of its group.
 */

/** What can be dragged: a list of the layout, or the favourites (kept on their own). */
type SortKind = OrderKind | 'favourite'

interface Dragged {
  kind: SortKind
  scope: string
  key: string
  label: string
}

let dragged: Dragged | null = null

type Side = 'before' | 'after'

/** The insertion line, drawn like the page tree's. */
export const insertionClasses: Record<Side, string> = {
  before:
    'before:pointer-events-none before:absolute before:inset-x-1 before:-top-px before:z-10 before:h-0.5 before:rounded-full before:bg-secondary',
  after:
    'after:pointer-events-none after:absolute after:inset-x-1 after:-bottom-px after:z-10 after:h-0.5 after:rounded-full after:bg-secondary',
}

export function useSortable({
  kind,
  scope,
  id,
  label,
  enabled,
  onMove,
}: {
  kind: SortKind
  scope: string
  id: string
  /** What the browser shows as the dragged text. */
  label: string
  enabled: boolean
  /** Called with the moved entry's key and label. */
  onMove: (key: string, placement: Placement, label: string) => void
}) {
  const [side, setSide] = useState<Side | null>(null)

  function accepts(): boolean {
    return enabled && dragged !== null && dragged.kind === kind && dragged.scope === scope
  }

  const handle = {
    draggable: enabled || undefined,
    onDragStart(event: DragEvent) {
      if (!enabled) return
      // Inside a section, an entry is dragged, not the section around it.
      event.stopPropagation()
      dragged = { kind, scope, key: id, label }
      event.dataTransfer.effectAllowed = 'move'
      event.dataTransfer.setData('text/plain', label)
    },
    onDragEnd() {
      dragged = null
    },
  }

  const target = {
    onDragOver(event: DragEvent<HTMLElement>) {
      if (!accepts()) return
      event.stopPropagation()
      if (dragged!.key === id) {
        setSide(null)
        return
      }
      event.preventDefault()
      event.dataTransfer.dropEffect = 'move'
      const box = event.currentTarget.getBoundingClientRect()
      setSide(event.clientY - box.top < box.height / 2 ? 'before' : 'after')
    },
    onDragLeave(event: DragEvent<HTMLElement>) {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setSide(null)
    },
    onDrop(event: DragEvent) {
      const at = side
      setSide(null)
      if (!accepts() || !at) return
      event.preventDefault()
      event.stopPropagation()
      const source = dragged!
      dragged = null
      onMove(source.key, at === 'before' ? { before: id } : { after: id }, source.label)
    },
  }

  return { handle, target, indicator: cn(side && insertionClasses[side]) }
}
