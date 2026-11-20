/**
 * Which labels of the graph are drawn. Every node has one, but they are shown by priority (what
 * the person is looking at, then the hubs and groups, then the rest only when zoomed in enough)
 * and placed greedily in screen space, so that two labels never overlap.
 */

/** Below this zoom only the labels that always show are drawn. */
export const LABEL_ZOOM = 0.85

/** The size of a label on screen: readable at any zoom, a little larger when zoomed in. */
export function labelFontSize(zoom: number, strong: boolean): number {
  const size = Math.min(14, Math.max(11.5, 11.5 * zoom))
  return strong ? size + 1 : size
}

export function ellipsis(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1).trimEnd()}…` : text
}

export interface LabelSubject {
  id: string
  degree: number
  /** A group of leaves, or a hub: shown whatever the zoom. */
  prominent: boolean
}

export interface LabelContext {
  zoom: number
  focusId: string | null
  selectedId: string | null
  centerId: string | null
  /** The nodes joined to the focus, when something is hovered or selected. */
  near: Set<string> | null
}

/**
 * How much a label matters, or null when it is not drawn at this zoom. The node in focus comes
 * first, then the selected one, the centre, the neighbours of the focus, groups and hubs, and the
 * rest by how connected they are.
 */
export function labelPriority(subject: LabelSubject, context: LabelContext): number | null {
  const { id } = subject
  if (id === context.focusId) return 5_000_000
  if (id === context.selectedId) return 4_000_000
  if (id === context.centerId) return 3_000_000
  if (context.near?.has(id)) return 2_000_000 + subject.degree
  if (subject.prominent) return 1_000_000 + subject.degree
  // While something is in focus, the rest keep quiet.
  if (context.near) return null
  return context.zoom >= LABEL_ZOOM ? subject.degree : null
}

export interface LabelBox {
  id: string
  /** The rectangle of the label on screen. */
  x: number
  y: number
  width: number
  height: number
  priority: number
}

const CELL = 96

/**
 * The labels that fit, highest priority first: a label that would overlap one already placed, or
 * that falls outside the view, is left out.
 */
export function placeLabels(
  boxes: LabelBox[],
  view: { width: number; height: number },
  gap = 3,
): Set<string> {
  const placed = new Set<string>()
  const grid = new Map<string, LabelBox[]>()
  const sorted = [...boxes].sort((a, b) => b.priority - a.priority || a.id.localeCompare(b.id))
  for (const box of sorted) {
    if (
      box.x + box.width < 0 ||
      box.y + box.height < 0 ||
      box.x > view.width ||
      box.y > view.height
    )
      continue
    const x0 = Math.floor((box.x - gap) / CELL)
    const x1 = Math.floor((box.x + box.width + gap) / CELL)
    const y0 = Math.floor((box.y - gap) / CELL)
    const y1 = Math.floor((box.y + box.height + gap) / CELL)
    let free = true
    for (let cx = x0; cx <= x1 && free; cx += 1) {
      for (let cy = y0; cy <= y1 && free; cy += 1) {
        for (const other of grid.get(`${cx}:${cy}`) ?? []) {
          if (
            box.x - gap < other.x + other.width &&
            box.x + box.width + gap > other.x &&
            box.y - gap < other.y + other.height &&
            box.y + box.height + gap > other.y
          ) {
            free = false
            break
          }
        }
      }
    }
    if (!free) continue
    placed.add(box.id)
    for (let cx = x0; cx <= x1; cx += 1) {
      for (let cy = y0; cy <= y1; cy += 1) {
        const key = `${cx}:${cy}`
        grid.set(key, [...(grid.get(key) ?? []), box])
      }
    }
  }
  return placed
}
