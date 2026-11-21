import { BlockNoteEditor } from '@blocknote/core'
import { withCollaboration } from '@blocknote/core/yjs'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Y from 'yjs'
import { pageSchema } from './schema'
import type { WebsocketProvider } from 'y-websocket'
import { sendAnswerInsertion, sendWritingEdit } from './realtimeSession'
import { collaborativeUndo, isolateUndo } from './undo'

import { PAGE_FRAGMENT, proposalUpdate } from './writingEditor'
const mounted: HTMLElement[] = []

afterEach(() => {
  for (const element of mounted.splice(0)) element.remove()
})

function editorOn(doc: Y.Doc) {
  const editor = BlockNoteEditor.create(
    withCollaboration({
      schema: pageSchema,
      extensions: [collaborativeUndo()],
      collaboration: {
        fragment: doc.getXmlFragment(PAGE_FRAGMENT),
        user: { name: 'Ada', color: '#000' },
      },
    }),
  )
  const element = document.createElement('div')
  document.body.append(element)
  mounted.push(element)
  editor.mount(element)
  return { editor, element }
}

/** Types at the end of the first block, as one change of this person. */
function type(editor: BlockNoteEditor<never, never, never>, text: string) {
  const view = editor.prosemirrorView!
  const end = view.state.doc.firstChild!.firstChild!.nodeSize - 1
  view.dispatch(view.state.tr.insertText(text, end))
}

const text = (doc: Y.Doc) => doc.getXmlFragment(PAGE_FRAGMENT).toDOM().textContent

/** A document as the server hands it over: written by someone else, before this editor opens it. */
function pageWith(content: string): Y.Doc {
  const source = new Y.Doc()
  type(editorOn(source).editor as never, content)
  const doc = new Y.Doc()
  Y.applyUpdate(doc, Y.encodeStateAsUpdate(source), 'server')
  return doc
}

describe('collaborativeUndo', () => {
  it('undoes and redoes what this person typed once the editor is mounted', () => {
    const doc = pageWith('Base')
    const { editor } = editorOn(doc)
    type(editor as never, ' and more')
    expect(text(doc)).toBe('Base and more')
    editor.undo()
    expect(text(doc)).toBe('Base')
    editor.redo()
    expect(text(doc)).toBe('Base and more')
  })

  it('keeps working after the editor is unmounted and mounted again', () => {
    // As React's strict mode does, and a page turning read-only and back.
    const doc = pageWith('Base')
    const { editor, element } = editorOn(doc)
    type(editor as never, ' before')
    editor.unmount()
    editor.mount(element)
    type(editor as never, ' after')
    expect(text(doc)).toBe('Base before after')
    editor.undo()
    expect(text(doc)).toBe('Base')
  })

  it('never takes away what another person wrote meanwhile', () => {
    const mine = new Y.Doc()
    const theirs = new Y.Doc()
    mine.on('update', (update: Uint8Array, origin: unknown) => {
      if (origin !== 'remote') Y.applyUpdate(theirs, update, 'remote')
    })
    theirs.on('update', (update: Uint8Array, origin: unknown) => {
      if (origin !== 'remote') Y.applyUpdate(mine, update, 'remote')
    })
    const other = editorOn(theirs).editor
    type(other as never, 'Theirs.')
    const { editor } = editorOn(mine)
    type(editor as never, ' Mine.')
    type(other as never, ' Again.')
    expect(text(mine)).toBe('Theirs. Mine. Again.')
    editor.undo()
    expect(text(mine)).toBe('Theirs. Again.')
    expect(text(theirs)).toBe('Theirs. Again.')
  })
})

it('keeps a refused answer out of undo history and undoes a committed insertion once', async () => {
  const doc = pageWith('Base')
  const { editor } = editorOn(doc)
  const draft = new Y.Doc()
  Y.applyUpdate(draft, Y.encodeStateAsUpdate(doc))
  const origin = editorOn(draft).editor
  origin.insertBlocks([{ type: 'paragraph', content: 'Accepted' }], origin.document[0]!, 'after')
  const update = Y.encodeStateAsUpdate(draft, Y.encodeStateVector(doc))
  const socket = Object.assign(new EventTarget(), { readyState: WebSocket.OPEN, send: () => {} })
  const provider = { ws: socket, synced: true, doc } as unknown as WebsocketProvider
  const insert = () =>
    sendAnswerInsertion(provider, 'signed proposal', editor.document[0]!.id, (edit, origin) =>
      isolateUndo(editor, edit, origin),
    )
  const refused = insert()
  socket.dispatchEvent(new CustomEvent('answer-result', { detail: new Uint8Array([7, 2]) }))
  expect(await refused).toBe('audience')
  expect(text(doc)).toBe('Base')
  const accepted = insert()
  socket.dispatchEvent(
    new CustomEvent('answer-result', { detail: new Uint8Array([7, 1, ...update]) }),
  )
  expect(await accepted).toBeUndefined()
  expect(text(doc)).toBe('BaseAccepted')
  editor.undo()
  expect(text(doc)).toBe('Base')
})

it.each([false, true])('applies a detached rewrite only when committed (%s)', async (committed) => {
  const doc = pageWith('Base')
  const { editor } = editorOn(doc)
  const peer = new Y.Doc()
  Y.applyUpdate(peer, Y.encodeStateAsUpdate(doc))
  const other = editorOn(peer).editor
  peer.on('update', (update: Uint8Array) => Y.applyUpdate(doc, update, 'peer'))
  const plan = editor.prosemirrorState.doc.toJSON()
  plan.content[0].content[0].content[0] = {
    type: 'bulletListItem',
    content: [{ type: 'text', text: 'Rewritten' }],
  }
  const socket = Object.assign(new EventTarget(), { readyState: WebSocket.OPEN, send: vi.fn() })
  const provider = { ws: socket, synced: true, doc } as unknown as WebsocketProvider
  const updates = vi.fn()
  doc.on('update', updates)

  const update = proposalUpdate(editor, doc, plan)
  const result = sendWritingEdit(provider, 'proposal', update, (edit, origin) =>
    isolateUndo(editor, edit, origin),
  )
  expect(text(doc)).toBe('Base')
  expect(updates).not.toHaveBeenCalled()
  if (committed) {
    socket.dispatchEvent(
      new CustomEvent('writing-result', { detail: new Uint8Array([5, 1, ...update]) }),
    )
    expect(await result).toBeUndefined()
    expect(editor.document[0]?.type).toBe('bulletListItem')
    expect(text(doc)).toBe('Rewritten')
  } else {
    type(other as never, ' with a peer edit')
    socket.dispatchEvent(new CustomEvent('writing-result', { detail: new Uint8Array([5, 0]) }))
    expect(await result).toBe('changed')
    expect(text(doc)).toBe('Base with a peer edit')
  }
  expect(socket.send).toHaveBeenCalledTimes(1)
  expect(updates).toHaveBeenCalledTimes(1)
  editor.undo()
  expect(text(doc)).toBe(committed ? 'Base' : 'Base with a peer edit')
})
