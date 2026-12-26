import { BlockNoteEditor } from '@blocknote/core'
import { cleanup, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { addAnchor } from './anchor'
import { commentAnchors } from './anchorExtension'
import { CommentsInEditor } from './CommentsInEditor'

const state = vi.hoisted(() => ({
  editor: null as unknown,
  comments: null as unknown,
}))

vi.mock('@blocknote/react', () => ({
  useBlockNoteEditor: () => state.editor,
  useComponentsContext: () => null,
  useEditorState: () => false,
}))
vi.mock('./CommentsContext', () => ({ useComments: () => state.comments }))
vi.mock('./Suggestion', () => ({ ReaderSuggestButton: () => null }))

const TEXT = 'Freeze the branch on Friday'
// Where the text of the first block starts in the document.
const START = 3
const END = START + 'Freeze the branch'.length

describe('the thread of the cursor', () => {
  let editor: BlockNoteEditor
  let host: HTMLElement
  const activate = vi.fn()

  beforeEach(() => {
    host = document.body.appendChild(document.createElement('div'))
    editor = BlockNoteEditor.create({
      extensions: [commentAnchors],
      initialContent: [{ type: 'paragraph', content: TEXT }],
    }) as unknown as BlockNoteEditor
    editor.mount(host)
    vi.spyOn(editor.prosemirrorView!, 'hasFocus').mockReturnValue(true)
    state.editor = editor
    activate.mockReset()
    addAnchor(editor, { from: START, to: END }, 'new')
  })

  afterEach(() => {
    cleanup()
    editor.unmount()
    host.remove()
  })

  /** The comments of the page, with the thread of the passage just sent and active. */
  function open() {
    state.comments = {
      registerEditor: vi.fn(),
      textChanged: vi.fn(),
      activate,
      startDraft: vi.fn(),
      activeId: 'new',
      draft: null,
      blockAnchors: new Map(),
    }
    render(<CommentsInEditor />)
  }

  const moveTo = (position: number) => editor._tiptapEditor.commands.setTextSelection(position)

  it('stays while the cursor touches its passage', () => {
    open()
    // Where the composer leaves it: right after the passage, outside the mark.
    moveTo(END)
    moveTo(START)
    expect(activate).not.toHaveBeenCalled()
  })

  it('does not give way to a passage around it', () => {
    addAnchor(editor, { from: START, to: START + TEXT.length }, 'around')
    open()
    moveTo(END)
    expect(activate).not.toHaveBeenCalled()
  })

  it('is left when the cursor moves away', () => {
    open()
    moveTo(END + 4)
    expect(activate).toHaveBeenCalledExactlyOnceWith(null)
  })
})
