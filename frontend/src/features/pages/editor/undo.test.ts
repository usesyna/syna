import { BlockNoteEditor } from '@blocknote/core'
import { withCollaboration } from '@blocknote/core/yjs'
import { afterEach, describe, expect, it } from 'vitest'
import * as Y from 'yjs'
import { pageSchema } from './schema'
import { collaborativeUndo } from './undo'

const FRAGMENT = 'document-store'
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
        fragment: doc.getXmlFragment(FRAGMENT),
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

const text = (doc: Y.Doc) => doc.getXmlFragment(FRAGMENT).toDOM().textContent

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
