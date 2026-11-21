/**
 * The shared document of a whiteboard and the scene Excalidraw shows, kept in
 * step. The layout is the server's (backend whiteboards/document.py):
 *
 * - `elements`: element id -> Y.Map { el: the element as JSON, pos: a fractional
 *   index for the z-order }. A deleted element stays, with `isDeleted: true`.
 * - `files`: Excalidraw file id -> { attachmentId, mimeType, created }, a
 *   reference to an uploaded image, never the image itself.
 *
 * Everything here is free of Excalidraw and of the network, so it can be tested
 * on its own; the canvas wires it to both.
 */
import * as Y from 'yjs'

export const ELEMENTS = 'elements'
export const FILES = 'files'

/** What the binding needs to know of an Excalidraw element. */
export interface BoardElement {
  readonly id: string
  readonly version: number
  readonly versionNonce: number
  /** Excalidraw's own fractional index, the z-order. */
  readonly index?: string | null
  readonly isDeleted?: boolean
  readonly type?: string
  readonly fileId?: string | null
}

export interface FileReference {
  attachmentId: string
  mimeType: string
  created: number
}

/** An element with its place in the z-order. */
export interface Placed<E> {
  el: E
  pos: string
}

/** One state of an element: two clients with the same stamp see the same element. */
export function stampOf(element: BoardElement): string {
  return `${element.version}:${element.versionNonce}`
}

/** Back to front: by position, then by id, the order the server uses too. */
export function byPosition(a: Placed<BoardElement>, b: Placed<BoardElement>): number {
  return compareKeys(a.pos, a.el.id, b.pos, b.el.id)
}

function compareKeys(posA: string, idA: string, posB: string, idB: string): number {
  // Fractional indexes compare as plain strings, not by locale.
  if (posA !== posB) return posA < posB ? -1 : 1
  if (idA !== idB) return idA < idB ? -1 : 1
  return 0
}

/** A position right after `previous` (and before any key that does not start with it). */
export function positionAfter(previous: string | null): string {
  return previous === null ? 'a0' : `${previous}V`
}

/**
 * The positions of elements listed back to front: their own fractional index
 * while it keeps increasing, a key right after the previous one otherwise.
 */
export function positionsOf(elements: readonly BoardElement[]): string[] {
  const positions: string[] = []
  let previous: string | null = null
  for (const element of elements) {
    const own = element.index
    const position: string =
      typeof own === 'string' && own !== '' && (previous === null || own > previous)
        ? own
        : positionAfter(previous)
    positions.push(position)
    previous = position
  }
  return positions
}

/**
 * The local changes to write: the elements whose stamp differs from the one
 * last written or read, with their position. Unchanged elements cost nothing.
 */
export function localChanges<E extends BoardElement>(
  elements: readonly E[],
  synced: ReadonlyMap<string, string>,
): Placed<E>[] {
  let positions: string[] | null = null
  const changes: Placed<E>[] = []
  elements.forEach((element, index) => {
    if (synced.get(element.id) === stampOf(element)) return
    positions ??= positionsOf(elements)
    changes.push({ el: element, pos: positions[index]! })
  })
  return changes
}

/** A plain JSON copy: Excalidraw mutates its elements, the document must not see that. */
function plain<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

/**
 * Writes changed elements into the document as one transaction, and records
 * their stamps in `synced` so that they are not written again.
 */
export function writeChanges(
  doc: Y.Doc,
  changes: readonly Placed<BoardElement>[],
  synced: Map<string, string>,
  origin: unknown,
): void {
  if (changes.length === 0) return
  const elements = doc.getMap<unknown>(ELEMENTS)
  doc.transact(() => {
    for (const { el, pos } of changes) {
      const value = plain(el)
      const entry = elements.get(el.id)
      if (entry instanceof Y.Map) {
        entry.set('el', value)
        if (entry.get('pos') !== pos) entry.set('pos', pos)
      } else {
        const created = new Y.Map<unknown>()
        created.set('el', value)
        created.set('pos', pos)
        elements.set(el.id, created)
      }
      synced.set(el.id, stampOf(el))
    }
  }, origin)
}

function isElement(value: unknown): value is BoardElement {
  if (typeof value !== 'object' || value === null) return false
  const element = value as Record<string, unknown>
  return (
    typeof element.id === 'string' &&
    typeof element.version === 'number' &&
    typeof element.versionNonce === 'number'
  )
}

/** One entry of the elements map, or null when it does not have the expected shape. */
export function readEntry(entry: unknown): Placed<BoardElement> | null {
  if (!(entry instanceof Y.Map)) return null
  const element: unknown = entry.get('el')
  if (!isElement(element)) return null
  const pos: unknown = entry.get('pos')
  return { el: plain(element), pos: typeof pos === 'string' ? pos : '' }
}

/** The entries of some elements of the document; all of them without `ids`. */
export function readElements(doc: Y.Doc, ids?: Iterable<string>): Placed<BoardElement>[] {
  const elements = doc.getMap<unknown>(ELEMENTS)
  const found: Placed<BoardElement>[] = []
  if (ids) {
    for (const id of ids) {
      const entry = readEntry(elements.get(id))
      if (entry) found.push(entry)
    }
  } else {
    elements.forEach((value) => {
      const entry = readEntry(value)
      if (entry) found.push(entry)
    })
  }
  return found.sort(byPosition)
}

/** The ids of the elements touched by the events of one transaction. */
export function changedIds(events: readonly Y.YEvent<Y.AbstractType<unknown>>[]): Set<string> {
  const ids = new Set<string>()
  for (const event of events) {
    if (event.path.length === 0) {
      for (const key of event.changes.keys.keys()) ids.add(key)
    } else if (typeof event.path[0] === 'string') {
      ids.add(event.path[0])
    }
  }
  return ids
}

/**
 * The scene once elements read from the document are applied to the local one,
 * or null when nothing has to change.
 *
 * An element this person changed and that is not written yet keeps the local
 * version: it is written right after and wins in the document. The others take
 * the document's version, with its position as their index, and their stamps go
 * to `synced` so that Excalidraw's echo is not written back. A client that does
 * not write (a viewer) passes `keepLocal` false: the document always wins.
 */
export function mergeRemote<E extends BoardElement>(
  local: readonly E[],
  remote: readonly Placed<E>[],
  synced: Map<string, string>,
  keepLocal = true,
): E[] | null {
  const byId = new Map<string, E>()
  for (const element of local) byId.set(element.id, element)
  let changed = false
  for (const { el, pos } of remote) {
    const mine = byId.get(el.id)
    const stamp = stampOf(el)
    if (mine && stampOf(mine) === stamp) {
      synced.set(el.id, stamp)
      if (mine.index !== pos) {
        byId.set(el.id, { ...mine, index: pos })
        changed = true
      }
      continue
    }
    const pending = keepLocal && mine !== undefined && synced.get(el.id) !== stampOf(mine)
    if (pending) continue
    byId.set(el.id, { ...el, index: pos })
    synced.set(el.id, stamp)
    changed = true
  }
  if (!changed) return null
  return [...byId.values()].sort((a, b) => compareKeys(a.index ?? '', a.id, b.index ?? '', b.id))
}

// --- Images -----------------------------------------------------------------

export function isFileReference(value: unknown): value is FileReference {
  if (typeof value !== 'object' || value === null) return false
  const reference = value as Record<string, unknown>
  return typeof reference.attachmentId === 'string' && typeof reference.mimeType === 'string'
}

/** The URL an uploaded image is read from. */
export function attachmentUrl(reference: FileReference): string {
  return `/api/v1/attachments/${encodeURIComponent(reference.attachmentId)}/content`
}

/**
 * Images this person added that the document does not reference yet: the file
 * is loaded here, an element still shows it, and no upload is under way.
 */
export function filesToUpload(
  elements: readonly BoardElement[],
  localFiles: Readonly<Record<string, unknown>>,
  shared: { has: (id: string) => boolean },
  busy: ReadonlySet<string>,
): string[] {
  const ids = new Set<string>()
  for (const element of elements) {
    const fileId = element.fileId
    if (element.isDeleted || element.type !== 'image' || !fileId) continue
    if (fileId in localFiles && !shared.has(fileId) && !busy.has(fileId)) ids.add(fileId)
  }
  return [...ids]
}

/** References in the document whose image has yet to be verified on this canvas. */
export function filesToLoad(
  shared: Y.Map<unknown>,
  loaded: (id: string, reference: FileReference) => boolean,
  busy: ReadonlySet<string>,
): [string, FileReference][] {
  const missing: [string, FileReference][] = []
  shared.forEach((value, id) => {
    if (isFileReference(value) && !busy.has(id) && !loaded(id, value)) missing.push([id, value])
  })
  return missing
}

// --- Presence -----------------------------------------------------------------

/** What a client shares about itself; `user` is stamped by the server. */
export interface PresenceState {
  user?: { id?: string; name?: string; color?: string; canEdit?: boolean }
  pointer?: { x: number; y: number; tool: 'pointer' | 'laser' } | null
  button?: 'up' | 'down'
  selectedElementIds?: Record<string, true>
}

export interface Collaborator {
  id: string
  username: string
  color: { background: string; stroke: string }
  pointer?: { x: number; y: number; tool: 'pointer' | 'laser' }
  button?: 'up' | 'down'
  selectedElementIds?: Record<string, true>
}

export interface BoardPerson {
  id: string
  name: string
  canEdit: boolean
}

const FALLBACK_COLOR = '#4e6272'

/** Other people's pointers and selections, by awareness client. */
export function collaboratorsFrom(
  states: ReadonlyMap<number, unknown>,
  self: { clientId: number; userId: string },
): Map<string, Collaborator> {
  const collaborators = new Map<string, Collaborator>()
  for (const [clientId, raw] of states) {
    const state = raw as PresenceState
    const user = state.user
    if (clientId === self.clientId || !user?.id || !user.name || user.id === self.userId) continue
    const color = user.color ?? FALLBACK_COLOR
    collaborators.set(String(clientId), {
      id: user.id,
      username: user.name,
      color: { background: color, stroke: color },
      ...(state.pointer ? { pointer: state.pointer } : {}),
      ...(state.button ? { button: state.button } : {}),
      ...(state.selectedElementIds ? { selectedElementIds: state.selectedElementIds } : {}),
    })
  }
  return collaborators
}

/** The other people on the board, one entry per person whatever their tabs. */
export function peopleFrom(
  states: ReadonlyMap<number, unknown>,
  self: { clientId: number; userId: string },
): BoardPerson[] {
  const people = new Map<string, BoardPerson>()
  for (const [clientId, raw] of states) {
    const user = (raw as PresenceState).user
    if (clientId === self.clientId || !user?.id || !user.name || user.id === self.userId) continue
    const known = people.get(user.id)
    people.set(user.id, {
      id: user.id,
      name: user.name,
      canEdit: Boolean(user.canEdit) || Boolean(known?.canEdit),
    })
  }
  return [...people.values()].sort((a, b) => a.name.localeCompare(b.name))
}

/** A key of the selection, to tell when it changed. */
export function selectionKey(selected: Readonly<Record<string, boolean>>): string {
  return Object.keys(selected)
    .filter((id) => selected[id])
    .sort()
    .join(',')
}
