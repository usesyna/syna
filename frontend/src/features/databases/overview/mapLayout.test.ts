import { describe, expect, it } from 'vitest'
import {
  HEAD_HEIGHT,
  layoutMap,
  lineOf,
  ROW_HEIGHT,
  SHOWN_COLUMNS,
  shownColumns,
} from './mapLayout'
import type { DatabaseMap, MapDatabase, MapRelation } from './mapLayout'

function database(id: string, columns: MapDatabase['columns'] = []): MapDatabase {
  return { id, project_id: 'p', title: id, icon: null, level_rank: 0, rows: 0, columns }
}
const text = (count: number) =>
  Array.from({ length: count }, (_, index) => ({
    id: `t${index}`,
    name: `Text ${index}`,
    type: 'text' as const,
  }))
const relation = (id: string) => ({ id, name: id, type: 'relation' as const })
const line = (from: string, to: string, back: string | null = null): MapRelation => ({
  database_id: from,
  property_id: `to-${to}`,
  to_database_id: to,
  to_property_id: back,
})

describe('the map of the databases', () => {
  it('never lets two cards touch, related or not', () => {
    const ids = Array.from({ length: 24 }, (_, index) => `db${index}`)
    const map: DatabaseMap = {
      databases: ids.map((id, index) => database(id, text(index % 13))),
      // A hub with many, a chain, and the rest on their own.
      relations: [
        ...ids.slice(1, 9).map((id) => line('db0', id)),
        line('db10', 'db11'),
        line('db11', 'db12'),
        line('db12', 'db12'),
      ],
      has_more: false,
    }
    const at = layoutMap(map)
    const boxes = [...at.values()]
    expect(boxes).toHaveLength(ids.length)
    boxes.forEach((a, index) => {
      for (const b of boxes.slice(index + 1))
        expect(
          a.x + a.width <= b.x ||
            b.x + b.width <= a.x ||
            a.y + a.height <= b.y ||
            b.y + b.height <= a.y,
        ).toBe(true)
    })
    expect(layoutMap(map)).toEqual(at)
  })

  it('folds the columns of a wide database but never a relation', () => {
    const wide = database('wide', [...text(20), relation('to-other')])
    const { shown, more } = shownColumns(wide)
    expect(shown).toHaveLength(SHOWN_COLUMNS)
    expect(shown.at(-1)!.id).toBe('to-other')
    expect(more).toBe(11)
  })

  it('joins the row of the column to the side of the other card that faces it', () => {
    const databases = new Map([
      ['a', database('a', [...text(2), relation('to-b')])],
      ['b', database('b', [relation('to-a')])],
    ])
    const at = new Map([
      ['a', { x: 0, y: 0, width: 240, height: 200 }],
      ['b', { x: 600, y: 100, width: 240, height: 100 }],
    ])
    const there = lineOf(line('a', 'b', 'to-a'), databases, at)
    expect(there.from).toEqual({ x: 240, y: HEAD_HEIGHT + 2.5 * ROW_HEIGHT, side: 1 })
    expect(there.to).toEqual({ x: 600, y: 100 + HEAD_HEIGHT + ROW_HEIGHT / 2, side: -1 })
    // Towards itself: out and back on the same side.
    const loop = lineOf(line('a', 'a'), databases, at)
    expect([loop.from.side, loop.to.side]).toEqual([1, 1])
  })
})
