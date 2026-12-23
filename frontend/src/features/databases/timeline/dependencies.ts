import type { Property, Row } from '../model/types'

/** The relation that says which rows a row waits for, when the database has one. */
export function dependencyOf(properties: Property[]): Property | undefined {
  return properties.find((prop) => prop.type === 'relation' && Boolean(prop.config.dependency))
}

/** The ids of the rows a row waits for. */
export function linkedIds(row: Row, dependency: Property): string[] {
  const value = row.values[dependency.id]
  if (!Array.isArray(value)) return []
  return value.map((item) =>
    typeof item === 'string' ? item : String((item as { id: unknown }).id),
  )
}

export type Arrow = { key: string; path: string; head: string; late: boolean }

const TURN = 8

/**
 * The arrows from the end of each row to the start of the rows that wait for it, between
 * the rows loaded, when either end is among those on screen. An arrow that goes back in
 * time is `late`: the row starts before the one it waits for is over.
 */
export function arrowsBetween(
  rows: Row[],
  dependency: Property,
  placeOf: (row: Row) => { left: number; right: number } | null,
  shown: { first: number; last: number },
  height: number,
): Arrow[] {
  const index = new Map(rows.map((row, at) => [row.id, at]))
  const arrows: Arrow[] = []
  rows.forEach((row, to) => {
    for (const id of linkedIds(row, dependency)) {
      const from = index.get(id)
      if (from === undefined || from === to) continue
      if (Math.max(from, to) < shown.first || Math.min(from, to) > shown.last) continue
      const start = placeOf(rows[from]!)
      const end = placeOf(row)
      if (!start || !end) continue
      const x1 = start.right
      const x2 = end.left
      const y1 = from * height + height / 2
      const y2 = to * height + height / 2
      const late = x2 < x1
      // Between the two rows, so that the line does not run through a bar.
      const middle = y1 + (to > from ? height / 2 : -height / 2)
      arrows.push({
        key: `${id}-${row.id}`,
        late,
        path:
          x2 - x1 >= TURN * 2
            ? `M${x1} ${y1}H${x1 + TURN}V${y2}H${x2 - 1}`
            : `M${x1} ${y1}H${x1 + TURN}V${middle}H${x2 - TURN}V${y2}H${x2 - 1}`,
        head: `M${x2 - 5} ${y2 - 4}L${x2 - 1} ${y2}L${x2 - 5} ${y2 + 4}`,
      })
    }
  })
  return arrows
}
