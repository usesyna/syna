import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  createTeller,
  FADES_MS,
  IDLE_MS,
  placePerson,
  REPEAT_MS,
  SAY_EVERY_MS,
  useRowPeople,
} from './cellPresence'
import type { CellPlace } from './cellPresence'

beforeEach(() => vi.useFakeTimers())
afterEach(() => {
  act(() => void vi.runAllTimers())
  vi.useRealTimers()
})

function setup(writing = () => false) {
  const said: string[] = []
  const teller = createTeller(
    (place: CellPlace, here: boolean) =>
      said.push(`${here ? '+' : '-'}${place.rowId}.${place.propertyId}`),
    writing,
  )
  return { said, teller }
}

const at = (rowId: string, propertyId = 'title') => ({ rowId, propertyId })

describe('saying where the person is', () => {
  it('tells where a fast walk ends, not every step', () => {
    const { said, teller } = setup()
    teller.move(at('a'))
    vi.advanceTimersByTime(0)
    for (const id of ['b', 'c', 'd', 'e']) {
      teller.move(at(id))
      vi.advanceTimersByTime(100)
    }
    vi.advanceTimersByTime(SAY_EVERY_MS)
    expect(said).toEqual(['+a.title', '+e.title'])
    teller.stop()
    expect(said.at(-1)).toBe('-e.title')
  })

  it('repeats it while the person stays, and stops once they are idle', () => {
    const { said, teller } = setup()
    teller.move(at('a'))
    vi.advanceTimersByTime(REPEAT_MS * 2)
    expect(said).toEqual(['+a.title', '+a.title', '+a.title'])
    vi.advanceTimersByTime(IDLE_MS)
    expect(said.at(-1)).toBe('-a.title')
    const count = said.length
    vi.advanceTimersByTime(IDLE_MS)
    expect(said).toHaveLength(count)
  })

  it('never takes who is writing for idle', () => {
    const { said, teller } = setup(() => true)
    teller.move(at('a'))
    vi.advanceTimersByTime(IDLE_MS * 2)
    expect(said).not.toContain('-a.title')
    teller.stop()
  })

  it('says nothing when the person was never on a cell', () => {
    const { said, teller } = setup()
    teller.move(null)
    teller.stop()
    expect(said).toEqual([])
  })
})

describe('the others on the cells of a row', () => {
  const event = (row: string, property: string | null, user = 'anna') => ({
    database_id: 'db',
    row_id: row,
    property_id: property,
    user_id: user,
    name: user,
  })

  it('follows a person from row to row and forgets them when they leave', () => {
    const first = renderHook(() => useRowPeople('one'))
    const second = renderHook(() => useRowPeople('two'))
    act(() => placePerson(event('one', 'title')))
    expect(first.result.current).toEqual([{ userId: 'anna', name: 'anna', propertyId: 'title' }])
    act(() => placePerson(event('two', 'points')))
    expect(first.result.current).toEqual([])
    expect(second.result.current).toHaveLength(1)
    // A late goodbye from the first row, from another screen.
    act(() => placePerson(event('one', null)))
    expect(second.result.current).toHaveLength(1)
    act(() => placePerson(event('two', null)))
    expect(second.result.current).toEqual([])
  })

  it('fades a place that is not said again', () => {
    const view = renderHook(() => useRowPeople('one'))
    act(() => placePerson(event('one', 'title')))
    act(() => void vi.advanceTimersByTime(FADES_MS - 1000))
    expect(view.result.current).toHaveLength(1)
    act(() => void vi.advanceTimersByTime(2000))
    expect(view.result.current).toEqual([])
  })

  it('leaves the other rows alone when one changes', () => {
    act(() => placePerson(event('one', 'title')))
    const view = renderHook(() => useRowPeople('one'))
    const before = view.result.current
    act(() => placePerson(event('two', 'title', 'bruno')))
    expect(view.result.current).toBe(before)
  })
})
