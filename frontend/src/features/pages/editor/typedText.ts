import * as Y from 'yjs'

/** The paragraphs that some updates of this document wrote in, as plain text. */
export function typedText(doc: Y.Doc, updates: Uint8Array[]): string {
  const written = new Set<Y.XmlText>()
  for (const update of updates) {
    for (const { id, length } of Y.decodeUpdate(update).structs) {
      // One struct of an update can be several in the document, once others wrote between.
      for (let clock = id.clock; clock < id.clock + length;) {
        const item = Y.getItem(doc.store, Y.createID(id.client, clock))
        clock = item.id.clock + item.length
        if (item instanceof Y.Item && item.parent instanceof Y.XmlText) written.add(item.parent)
      }
    }
  }
  return [...written]
    .filter((text) => !text._item?.deleted)
    .map((text) =>
      (text.toDelta() as { insert?: unknown }[])
        .map(({ insert }) => (typeof insert === 'string' ? insert : ''))
        .join(''),
    )
    .filter((line) => line.trim())
    .join('\n')
}
