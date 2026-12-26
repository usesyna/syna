import { componentsOf, layoutOverview, packBoxes } from '@/features/graph/layout'
import type { Schemas } from '@/api/client'

export type DatabaseMap = Schemas['DatabaseMap']
export type MapDatabase = Schemas['MapDatabase']
export type MapRelation = Schemas['MapRelation']

export interface Box {
  x: number
  y: number
  width: number
  height: number
}

/** Columns a card lists before it says how many more there are. */
export const SHOWN_COLUMNS = 10
export const CARD_WIDTH = 240
/** Heights the card is drawn with (`DatabaseCard`): the lines meet its rows. */
export const HEAD_HEIGHT = 58
export const ROW_HEIGHT = 26
const FOOT = 7
/** The canvas is wide and low, under the header and the tabs of the project. */
const ASPECT = 2.4

/** The columns a card lists, in their order: every relation, and the first of the others. */
export function shownColumns(database: MapDatabase) {
  let left = SHOWN_COLUMNS - database.columns.filter((column) => column.type === 'relation').length
  const shown = database.columns.filter((column) => column.type === 'relation' || left-- > 0)
  return { shown, more: database.columns.length - shown.length }
}

function heightOf(database: MapDatabase) {
  const { shown, more } = shownColumns(database)
  const rows = shown.length + (more ? 1 : 0)
  return HEAD_HEIGHT + (rows ? rows * ROW_HEIGHT + FOOT : 0)
}

/**
 * Where each card goes: databases related to each other near one another, those with no
 * relation in rows beside them. The same databases always land in the same places.
 */
export function layoutMap(map: DatabaseMap): Map<string, Box> {
  const size = new Map(
    map.databases.map((database) => [
      database.id,
      { width: CARD_WIDTH, height: heightOf(database) },
    ]),
  )
  const edges = map.relations.map((relation) => ({
    source: relation.database_id,
    target: relation.to_database_id,
    // The layout only looks at what each line joins.
    type: 'links' as const,
  }))
  const parts = componentsOf(
    map.databases.map((database) => database.id),
    edges,
  ).map((ids) => {
    const inside = new Set(ids)
    const at = layoutOverview(
      ids.map((id) => ({ id, radius: Math.hypot(CARD_WIDTH, size.get(id)!.height) / 2 })),
      edges.filter((edge) => inside.has(edge.source) && inside.has(edge.target)),
    )
    const boxes = ids.map((id) => {
      const { width, height } = size.get(id)!
      const middle = at.get(id)!
      return { id, x: middle.x - width / 2, y: middle.y - height / 2, width, height }
    })
    return { boxes, bounds: boundsOf(boxes) }
  })
  const corners = packBoxes(
    parts.map((part) => part.bounds),
    ASPECT,
  )
  const placed = new Map<string, Box>()
  parts.forEach(({ boxes, bounds }, index) => {
    for (const { id, ...box } of boxes)
      placed.set(id, {
        ...box,
        x: box.x - bounds.x + corners[index]!.x,
        y: box.y - bounds.y + corners[index]!.y,
      })
  })
  return placed
}

export function boundsOf(boxes: Iterable<Box>): Box {
  const all = [...boxes]
  if (!all.length) return { x: 0, y: 0, width: 1, height: 1 }
  const x = Math.min(...all.map((box) => box.x))
  const y = Math.min(...all.map((box) => box.y))
  return {
    x,
    y,
    width: Math.max(...all.map((box) => box.x + box.width)) - x,
    height: Math.max(...all.map((box) => box.y + box.height)) - y,
  }
}

interface End {
  x: number
  y: number
  /** The side of the card the line leaves from. */
  side: 1 | -1
}

export interface Line {
  from: End
  to: End
  path: string
}

function heightAt(database: MapDatabase, propertyId: string | null) {
  const index = propertyId
    ? shownColumns(database).shown.findIndex((column) => column.id === propertyId)
    : -1
  return index < 0 ? HEAD_HEIGHT / 2 : HEAD_HEIGHT + (index + 0.5) * ROW_HEIGHT
}

/** The line of a relation, from the row of its column to the other card (or its column). */
export function lineOf(
  relation: MapRelation,
  databases: Map<string, MapDatabase>,
  at: Map<string, Box>,
): Line {
  const a = at.get(relation.database_id)!
  const b = at.get(relation.to_database_id)!
  // Cards one above the other are joined on the same side; the others face each other.
  const apart = b.x - a.x
  const beside = Math.abs(apart) >= CARD_WIDTH
  const out = beside ? (Math.sign(apart) as 1 | -1) : 1
  const end = (box: Box, id: string, propertyId: string | null, side: 1 | -1): End => ({
    x: side > 0 ? box.x + box.width : box.x,
    y: box.y + heightAt(databases.get(id)!, propertyId),
    side,
  })
  const from = end(a, relation.database_id, relation.property_id, out)
  const to = end(
    b,
    relation.to_database_id,
    relation.to_property_id,
    beside ? (-out as 1 | -1) : out,
  )
  const reach = beside ? Math.max(40, Math.abs(to.x - from.x) / 2) : 56
  const path = `M${from.x} ${from.y}C${from.x + from.side * reach} ${from.y} ${to.x + to.side * reach} ${to.y} ${to.x} ${to.y}`
  return { from, to, path }
}
