import * as Y from 'yjs'

/** Some clocks of the person writing here: from the first to before the second, in order. */
type Range = [from: number, to: number]

/** What of the document this person surely typed: `watchTyping` fills it. */
export type Typed = Range[]

const isText = (item: unknown): item is Y.Item & { content: Y.ContentString } =>
  item instanceof Y.Item && item.content instanceof Y.ContentString

const within = (typed: Typed, from: number, to: number) =>
  typed.some(([start, end]) => start <= from && to <= end)

// What the keyboard writes: not what is pasted, undone, or put there by the editor or a tool.
const KEYS = new Set([
  'insertText',
  'insertCompositionText',
  'insertReplacementText',
  'insertFromDictation',
])
// How long after a key the document may follow.
const FOLLOWS_MS = 1000

/**
 * Notes in `typed` what is surely typed by this person. A document says who wrote each letter,
 * but the editor also writes again, as theirs, the words of others that it moves: when a
 * paragraph is split, or turned into another. So it is typed only what the keyboard just gave,
 * where nothing of others was deleted meanwhile.
 */
export function watchTyping(doc: Y.Doc, typed: Typed): () => void {
  let key: { text: string; at: number } | null = null
  const onInput = (event: InputEvent) => {
    key = KEYS.has(event.inputType) && event.data ? { text: event.data, at: Date.now() } : null
  }
  const other = (event: Event) => {
    // A letter comes with its own input after this.
    if (event instanceof KeyboardEvent && event.key.length === 1) return
    if (event instanceof KeyboardEvent && ['Unidentified', 'Process', 'Shift'].includes(event.key))
      return
    key = null
  }
  const onTransaction = (transaction: Y.Transaction) => {
    if (!transaction.local) return
    const client = doc.clientID
    const from = transaction.beforeState.get(client) ?? 0
    const to = transaction.afterState.get(client) ?? 0
    if (to <= from || !key || Date.now() - key.at > FOLLOWS_MS) return
    let written = ''
    for (let clock = from; clock < to;) {
      const item = Y.getItem(doc.store, Y.createID(client, clock))
      const next = item.id.clock + item.length
      if (isText(item)) written += item.content.str.slice(clock - item.id.clock)
      clock = next
    }
    if (!written || !key.text.includes(written)) return
    let own = true
    Y.iterateDeletedStructs(transaction, transaction.deleteSet, (item) => {
      const { id, length } = item
      if (isText(item) && !(id.client === client && within(typed, id.clock, id.clock + length)))
        own = false
    })
    if (!own) return
    const last = typed.at(-1)
    if (last?.[1] === from) last[1] = to
    else typed.push([from, to])
  }
  const others = ['keydown', 'pointerdown', 'paste', 'drop'] as const
  window.addEventListener('beforeinput', onInput, true)
  for (const type of others) window.addEventListener(type, other, true)
  doc.on('afterTransaction', onTransaction)
  return () => {
    window.removeEventListener('beforeinput', onInput, true)
    for (const type of others) window.removeEventListener(type, other, true)
    doc.off('afterTransaction', onTransaction)
  }
}

/**
 * What some updates of this document wrote, as plain text. `typed`: only what this person surely
 * typed; `whole`: the paragraphs around it, with what others wrote there.
 */
export function typedText(
  doc: Y.Doc,
  updates: Uint8Array[],
  sure: Typed,
): { typed: string; whole: string } {
  const written = new Map<Y.XmlText, Set<number>>()
  for (const update of updates) {
    for (const { id, length } of Y.decodeUpdate(update).structs) {
      // One struct of an update can be several in the document, once others wrote between.
      for (let clock = id.clock; clock < id.clock + length;) {
        const item = Y.getItem(doc.store, Y.createID(id.client, clock))
        const end = Math.min(item.id.clock + item.length, id.clock + length)
        if (item instanceof Y.Item && item.parent instanceof Y.XmlText) {
          const clocks = written.get(item.parent) ?? new Set()
          written.set(item.parent, clocks)
          if (isText(item) && id.client === doc.clientID)
            for (let one = clock; one < end; one += 1)
              if (within(sure, one, one + 1)) clocks.add(one)
        }
        clock = item.id.clock + item.length
      }
    }
  }
  const lines = [...written].filter(([text]) => !text._item?.deleted)
  const joined = (of: string[]) => of.filter((line) => line.trim()).join('\n')
  return {
    typed: joined(lines.map(([text, clocks]) => piecesOf(text, clocks, doc.clientID))),
    whole: joined(
      lines.map(([text]) =>
        (text.toDelta() as { insert?: unknown }[])
          .map(({ insert }) => (typeof insert === 'string' ? insert : ''))
          .join(''),
      ),
    ),
  }
}

/** The letters of a paragraph that are among `clocks`, apart where something else is between. */
function piecesOf(text: Y.XmlText, clocks: Set<number>, client: number): string {
  let all = ''
  let apart = false
  for (let item = text._start; item; item = item.right) {
    if (item.deleted || !item.countable) continue
    for (let index = 0; index < item.length; index += 1) {
      if (isText(item) && item.id.client === client && clocks.has(item.id.clock + index)) {
        if (apart && all) all += ' … '
        apart = false
        all += item.content.str[index]!
      } else apart = true
    }
  }
  return all
}
