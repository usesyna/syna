import { useCallback, useEffect, useRef, useSyncExternalStore } from 'react'
import { useRealtime, useRealtimeSend } from '@/api/RealtimeProvider'

/** A cell of a table: the cursor of a person is on it. */
export interface CellPlace {
  rowId: string
  propertyId: string
}

export interface CellPerson {
  userId: string
  name: string
  propertyId: string
}

/** The shortest time between two places said: a fast walk through cells tells where it ends. */
export const SAY_EVERY_MS = 1_000
/** A place is said again while the person stays, for who opens the table later. */
export const REPEAT_MS = 15_000
/** A person who has not moved for this long is not at the table any more. */
export const IDLE_MS = 5 * 60_000
/** A place that is not said again fades: the tab was closed, or the network dropped. */
export const FADES_MS = 40_000

// --- The others ----------------------------------------------------------------------

type Place = CellPerson & { rowId: string; until: number }

const nobody: CellPerson[] = []
/** Where each person is, per database. */
const places = new Map<string, Map<string, Place>>()
/** The people of each row, rebuilt when one moves, so that a row re-renders only for its own. */
let rows = new Map<string, CellPerson[]>()
const listeners = new Set<() => void>()
let fading: ReturnType<typeof setTimeout> | undefined

function rebuild() {
  const next = new Map<string, CellPerson[]>()
  let first = Infinity
  for (const people of places.values()) {
    for (const { rowId, userId, name, propertyId, until } of people.values()) {
      first = Math.min(first, until)
      next.set(rowId, [...(next.get(rowId) ?? []), { userId, name, propertyId }])
    }
  }
  for (const [rowId, people] of next) {
    const before = rows.get(rowId)
    const same =
      before?.length === people.length &&
      before.every(
        (person, index) =>
          person.userId === people[index]!.userId &&
          person.propertyId === people[index]!.propertyId &&
          person.name === people[index]!.name,
      )
    if (same) next.set(rowId, before)
  }
  rows = next
  clearTimeout(fading)
  if (first < Infinity) fading = setTimeout(fade, Math.max(0, first - Date.now()) + 50)
  for (const listener of listeners) listener()
}

function fade() {
  const now = Date.now()
  for (const [databaseId, people] of places) {
    for (const [userId, place] of people) if (place.until <= now) people.delete(userId)
    if (!people.size) places.delete(databaseId)
  }
  rebuild()
}

export interface CellEvent {
  database_id: string
  row_id: string
  property_id: string | null
  user_id: string
  name: string
}

/** Notes where a person is, or that they left. */
export function placePerson(event: CellEvent) {
  const people = places.get(event.database_id) ?? new Map<string, Place>()
  places.set(event.database_id, people)
  if (event.property_id === null) {
    // They may already be somewhere else, on another screen.
    if (people.get(event.user_id)?.rowId !== event.row_id) return
    people.delete(event.user_id)
  } else {
    people.set(event.user_id, {
      rowId: event.row_id,
      propertyId: event.property_id,
      userId: event.user_id,
      name: event.name,
      until: Date.now() + FADES_MS,
    })
  }
  rebuild()
}

/** The other people whose cursor is on a cell of this row. */
export function useRowPeople(rowId: string): CellPerson[] {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => rows.get(rowId) ?? nobody,
  )
}

// --- The person ------------------------------------------------------------------------

/**
 * Says where the person is: at most once a second, again every now and then while they
 * stay, and that they left. `still` tells whether a person who does not move is at work
 * all the same (they are writing in the cell).
 */
export function createTeller(say: (place: CellPlace, here: boolean) => void, still: () => boolean) {
  let place: CellPlace | null = null
  let said: CellPlace | null = null
  let saidAt = -Infinity
  let movedAt = 0
  let timer: ReturnType<typeof setTimeout> | undefined

  function next(delay: number) {
    clearTimeout(timer)
    timer = setTimeout(tell, delay)
  }

  function leave() {
    if (said) say(said, false)
    said = null
  }

  function tell() {
    const now = Date.now()
    saidAt = now
    if (still()) movedAt = now
    if (!place || document.hidden || now - movedAt >= IDLE_MS) {
      leave()
      // Coming back to the tab finds the person where they were.
      if (place && now - movedAt < IDLE_MS) next(REPEAT_MS)
      return
    }
    say(place, true)
    said = place
    next(REPEAT_MS)
  }

  return {
    leave,
    move(to: CellPlace | null) {
      if (to?.rowId === place?.rowId && to?.propertyId === place?.propertyId) return
      place = to
      movedAt = Date.now()
      next(Math.max(0, saidAt + SAY_EVERY_MS - movedAt))
    },
    stop() {
      clearTimeout(timer)
      leave()
      place = null
    },
  }
}

/**
 * Shares the cell the person is on with the others at the same table, and hears of
 * theirs. `where` reads the cell under the cursor; `subscribe` tells when it may have
 * changed.
 */
export function useCellPresence({
  me,
  enabled,
  subscribe,
  where,
  writing,
}: {
  me: string
  /** Nobody else is ever at a table of a personal workspace. */
  enabled: boolean
  subscribe: (listener: () => void) => () => void
  where: () => CellPlace | null
  writing: () => boolean
}) {
  const send = useRealtimeSend()
  const read = useRef({ where, writing })
  useEffect(() => {
    read.current = { where, writing }
  })
  useEffect(() => {
    if (!enabled) return
    const teller = createTeller(
      (place, here) =>
        void send({
          type: 'database_cell',
          row_id: place.rowId,
          property_id: here ? place.propertyId : null,
        }),
      () => read.current.writing(),
    )
    const moved = () => teller.move(read.current.where())
    const unsubscribe = subscribe(moved)
    moved()
    // A closed tab never unmounts.
    window.addEventListener('pagehide', teller.leave)
    return () => {
      window.removeEventListener('pagehide', teller.leave)
      unsubscribe()
      teller.stop()
    }
  }, [enabled, send, subscribe])
  useRealtime<CellEvent>(
    'database_cell.people',
    useCallback(
      (event) => {
        if (event.user_id !== me) placePerson(event)
      },
      [me],
    ),
  )
}
