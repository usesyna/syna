import { describe, expect, it } from 'vitest'
import * as Y from 'yjs'
import {
  byPosition,
  changedIds,
  collaboratorsFrom,
  ELEMENTS,
  FILES,
  filesToLoad,
  filesToUpload,
  localChanges,
  mergeRemote,
  peopleFrom,
  positionsOf,
  readElements,
  readEntry,
  selectionKey,
  stampOf,
  writeChanges,
} from './binding'
import type { BoardElement, Placed } from './binding'

interface TestElement extends BoardElement {
  x: number
}

let nonce = 1
function element(id: string, index: string | null, patch: Partial<TestElement> = {}): TestElement {
  nonce += 1
  return { id, index, version: 1, versionNonce: nonce, x: 0, type: 'rectangle', ...patch }
}

/** The next state of an element, as Excalidraw makes it: version up, a new nonce. */
function edited(previous: TestElement, patch: Partial<TestElement>): TestElement {
  nonce += 1
  return { ...previous, ...patch, version: previous.version + 1, versionNonce: nonce }
}

const LOCAL = Symbol('local')

/** Two documents that receive each other's updates, as through the server. */
function connectedPair(): [Y.Doc, Y.Doc] {
  const a = new Y.Doc()
  const b = new Y.Doc()
  a.on('update', (update: Uint8Array, origin: unknown) => {
    if (origin !== 'remote') Y.applyUpdate(b, update, 'remote')
  })
  b.on('update', (update: Uint8Array, origin: unknown) => {
    if (origin !== 'remote') Y.applyUpdate(a, update, 'remote')
  })
  return [a, b]
}

describe('positionsOf', () => {
  it('keeps the fractional index of each element while it increases', () => {
    expect(positionsOf([element('a', 'a0'), element('b', 'a1'), element('c', 'a2')])).toEqual([
      'a0',
      'a1',
      'a2',
    ])
  })

  it('makes a key after the previous one when an index is missing or out of order', () => {
    const positions = positionsOf([element('a', null), element('b', 'a0'), element('c', 'Zz')])
    expect(positions[0]).toBe('a0')
    expect(positions[1]! > positions[0]!).toBe(true)
    expect(positions[2]! > positions[1]!).toBe(true)
  })
})

describe('byPosition', () => {
  it('orders by position as plain strings, then by id', () => {
    const placed = (id: string, pos: string): Placed<BoardElement> => ({
      el: element(id, pos),
      pos,
    })
    const sorted = [placed('z', 'a1'), placed('b', 'a0V'), placed('a', 'a1'), placed('c', 'a0')]
      .sort(byPosition)
      .map((entry) => entry.el.id)
    expect(sorted).toEqual(['c', 'b', 'a', 'z'])
  })
})

describe('localChanges and writeChanges', () => {
  it('writes only the elements whose version changed', () => {
    const doc = new Y.Doc()
    const synced = new Map<string, string>()
    const first = element('a', 'a0')
    const second = element('b', 'a1')
    writeChanges(doc, localChanges([first, second], synced), synced, LOCAL)
    expect(readElements(doc).map((entry) => entry.el.id)).toEqual(['a', 'b'])

    const moved = edited(first, { x: 40 })
    const changes = localChanges([moved, second], synced)
    expect(changes.map((change) => change.el.id)).toEqual(['a'])

    let updates = 0
    doc.on('update', () => (updates += 1))
    writeChanges(doc, changes, synced, LOCAL)
    expect(updates).toBe(1)
    expect(localChanges([moved, second], synced)).toEqual([])
    expect(readEntry(doc.getMap(ELEMENTS).get('a'))?.el).toMatchObject({ x: 40, version: 2 })
  })

  it('keeps a deletion as isDeleted inside the element', () => {
    const doc = new Y.Doc()
    const synced = new Map<string, string>()
    const shape = element('a', 'a0')
    writeChanges(doc, localChanges([shape], synced), synced, LOCAL)
    const deleted = edited(shape, { isDeleted: true })
    writeChanges(doc, localChanges([deleted], synced), synced, LOCAL)
    expect(doc.getMap(ELEMENTS).size).toBe(1)
    expect(readElements(doc)[0]?.el.isDeleted).toBe(true)
  })

  it('stores a copy, not the object Excalidraw keeps mutating', () => {
    const doc = new Y.Doc()
    const synced = new Map<string, string>()
    const shape = element('a', 'a0')
    writeChanges(doc, localChanges([shape], synced), synced, LOCAL)
    ;(shape as { x: number }).x = 999
    expect(readEntry(doc.getMap(ELEMENTS).get('a'))?.el).toMatchObject({ x: 0 })
  })

  it('writes the new position of a reordered element only', () => {
    const doc = new Y.Doc()
    const synced = new Map<string, string>()
    const a = element('a', 'a0')
    const b = element('b', 'a1')
    writeChanges(doc, localChanges([a, b], synced), synced, LOCAL)
    // Excalidraw brings `a` to the front: a new index after `b`, and a new version.
    const front = edited(a, { index: 'a2' })
    const changes = localChanges([b, front], synced)
    expect(changes).toEqual([{ el: front, pos: 'a2' }])
    writeChanges(doc, changes, synced, LOCAL)
    expect(readElements(doc).map((entry) => entry.el.id)).toEqual(['b', 'a'])
  })
})

describe('mergeRemote', () => {
  it('adds and updates elements from the document, ordered by position', () => {
    const synced = new Map<string, string>()
    const local = [element('a', 'a0'), element('c', 'a2')]
    local.forEach((item) => synced.set(item.id, stampOf(item)))
    const remoteB = element('b', 'a1')
    const remoteA = edited(local[0]!, { x: 10 })
    const merged = mergeRemote(
      local,
      [
        { el: remoteA, pos: 'a0' },
        { el: remoteB, pos: 'a1' },
      ],
      synced,
    )
    expect(merged?.map((item) => item.id)).toEqual(['a', 'b', 'c'])
    expect(merged?.[0]).toMatchObject({ x: 10 })
    // Their stamps are known now: Excalidraw's echo is not written back.
    expect(localChanges(merged!, synced)).toEqual([])
  })

  it('keeps a local change that is not written yet', () => {
    const synced = new Map<string, string>()
    const shape = element('a', 'a0')
    synced.set('a', stampOf(shape))
    const mine = edited(shape, { x: 5 })
    const theirs = edited(shape, { x: 99 })
    expect(mergeRemote([mine], [{ el: theirs, pos: 'a0' }], synced)).toBeNull()
    expect(localChanges([mine], synced)).toHaveLength(1)
  })

  it('lets the document win for a client that does not write', () => {
    const synced = new Map<string, string>()
    const shape = element('a', 'a0')
    synced.set('a', stampOf(shape))
    const local = edited(shape, { x: 5 })
    const theirs = edited(shape, { x: 99 })
    expect(mergeRemote([local], [{ el: theirs, pos: 'a0' }], synced, false)?.[0]).toMatchObject({
      x: 99,
    })
  })

  it('does nothing for what this client wrote itself', () => {
    const synced = new Map<string, string>()
    const shape = element('a', 'a0')
    synced.set('a', stampOf(shape))
    expect(mergeRemote([shape], [{ el: shape, pos: 'a0' }], synced)).toBeNull()
  })

  it('orders equal positions by id, as the server does', () => {
    const synced = new Map<string, string>()
    const merged = mergeRemote(
      [],
      [
        { el: element('y', 'a1'), pos: 'a1' },
        { el: element('x', 'a1'), pos: 'a1' },
      ],
      synced,
    )
    expect(merged?.map((item) => item.id)).toEqual(['x', 'y'])
  })
})

describe('two clients through the document', () => {
  it('converge on drawing, moving and deleting', () => {
    const [docA, docB] = connectedPair()
    const syncedA = new Map<string, string>()
    const syncedB = new Map<string, string>()
    let sceneB: BoardElement[] = []
    docB.getMap(ELEMENTS).observeDeep((events, transaction) => {
      if (transaction.origin === LOCAL) return
      const merged = mergeRemote(sceneB, readElements(docB, changedIds(events)), syncedB)
      if (merged) sceneB = merged
    })

    const drawn = element('box', 'a0')
    writeChanges(docA, localChanges([drawn], syncedA), syncedA, LOCAL)
    expect(sceneB.map((item) => item.id)).toEqual(['box'])

    const moved = edited(drawn, { x: 120 })
    writeChanges(docA, localChanges([moved], syncedA), syncedA, LOCAL)
    expect(sceneB[0]).toMatchObject({ x: 120 })

    const deleted = edited(moved, { isDeleted: true })
    writeChanges(docA, localChanges([deleted], syncedA), syncedA, LOCAL)
    expect(sceneB[0]?.isDeleted).toBe(true)

    // Nothing to write back on B: no echo.
    expect(localChanges(sceneB, syncedB)).toEqual([])
    expect(readElements(docA)).toEqual(readElements(docB))
  })

  it('converge when both change the same element at once', () => {
    const docA = new Y.Doc()
    const docB = new Y.Doc()
    const synced = new Map<string, string>()
    const shape = element('a', 'a0')
    writeChanges(docA, localChanges([shape], synced), synced, LOCAL)
    Y.applyUpdate(docB, Y.encodeStateAsUpdate(docA))

    writeChanges(docA, [{ el: edited(shape, { x: 1 }), pos: 'a0' }], new Map(), LOCAL)
    writeChanges(docB, [{ el: edited(shape, { x: 2 }), pos: 'a0' }], new Map(), LOCAL)
    Y.applyUpdate(docA, Y.encodeStateAsUpdate(docB))
    Y.applyUpdate(docB, Y.encodeStateAsUpdate(docA))
    expect(readElements(docA)).toEqual(readElements(docB))
  })

  it('reports which elements a remote transaction touched', () => {
    const [docA, docB] = connectedPair()
    const seen: string[][] = []
    docB.getMap(ELEMENTS).observeDeep((events) => seen.push([...changedIds(events)].sort()))
    const synced = new Map<string, string>()
    const a = element('a', 'a0')
    const b = element('b', 'a1')
    writeChanges(docA, localChanges([a, b], synced), synced, LOCAL)
    writeChanges(docA, localChanges([edited(b, { x: 3 }), a], synced), synced, LOCAL)
    expect(seen).toEqual([['a', 'b'], ['b']])
  })
})

describe('images', () => {
  it('uploads the images added here that the document does not reference yet', () => {
    const doc = new Y.Doc()
    const files = doc.getMap<unknown>(FILES)
    files.set('known', { attachmentId: 'x', mimeType: 'image/png', created: 1 })
    const elements = [
      element('1', 'a0', { type: 'image', fileId: 'new' }),
      element('2', 'a1', { type: 'image', fileId: 'known' }),
      element('3', 'a2', { type: 'image', fileId: 'gone', isDeleted: true }),
      element('4', 'a3', { type: 'image', fileId: 'busy' }),
      element('5', 'a4', { type: 'image', fileId: 'elsewhere' }),
    ]
    const local = { new: {}, known: {}, gone: {}, busy: {} }
    expect(filesToUpload(elements, local, files, new Set(['busy']))).toEqual(['new'])
  })

  it('loads the images the document references and this client lacks', () => {
    const doc = new Y.Doc()
    const files = doc.getMap<unknown>(FILES)
    files.set('a', { attachmentId: 'att-a', mimeType: 'image/png', created: 1 })
    files.set('b', { attachmentId: 'att-b', mimeType: 'image/png', created: 1 })
    files.set('c', 'not a reference')
    expect(filesToLoad(files, (id) => id === 'a', new Set())).toEqual([
      ['b', { attachmentId: 'att-b', mimeType: 'image/png', created: 1 }],
    ])
  })
})

describe('presence', () => {
  const states = new Map<number, unknown>([
    [
      1,
      { user: { id: 'me', name: 'Ada', color: '#111' }, pointer: { x: 1, y: 1, tool: 'pointer' } },
    ],
    [2, { user: { id: 'me', name: 'Ada', color: '#111' } }],
    [
      3,
      {
        user: { id: 'grace', name: 'Grace', color: '#e03131', canEdit: true },
        pointer: { x: 10, y: 20, tool: 'pointer' },
        button: 'down',
        selectedElementIds: { box: true },
      },
    ],
    [4, { user: { id: 'grace', name: 'Grace', color: '#e03131' } }],
    [5, { user: { id: 'linus', name: 'Linus' } }],
    [6, {}],
  ])
  const self = { clientId: 1, userId: 'me' }

  it('turns other people into Excalidraw collaborators with their name and colour', () => {
    const collaborators = collaboratorsFrom(states, self)
    expect([...collaborators.keys()]).toEqual(['3', '4', '5'])
    expect(collaborators.get('3')).toEqual({
      id: 'grace',
      username: 'Grace',
      color: { background: '#e03131', stroke: '#e03131' },
      pointer: { x: 10, y: 20, tool: 'pointer' },
      button: 'down',
      selectedElementIds: { box: true },
    })
  })

  it('lists each other person once, sorted by name', () => {
    expect(peopleFrom(states, self)).toEqual([
      { id: 'grace', name: 'Grace', canEdit: true },
      { id: 'linus', name: 'Linus', canEdit: false },
    ])
  })

  it('keys a selection regardless of order', () => {
    expect(selectionKey({ b: true, a: true })).toBe(selectionKey({ a: true, b: true }))
    expect(selectionKey({ a: false })).toBe('')
  })
})
