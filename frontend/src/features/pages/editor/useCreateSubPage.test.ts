import { BlockNoteEditor } from '@blocknote/core'
import { afterEach, describe, expect, it } from 'vitest'
import { pageExtensions, pageSchema } from './schema'
import type { PageEditor } from './schema'
import { dropSlash, insertMention } from './useCreateSubPage'

const PAGE = '3d1e8c52-7a64-4c1f-9d0b-5b1f6a2c7e90'

let host: HTMLElement | null = null

function editorWith(...texts: string[]): PageEditor {
  const editor = BlockNoteEditor.create({
    schema: pageSchema,
    extensions: pageExtensions,
    initialContent: texts.map((text) => ({ type: 'paragraph', content: text })),
  }) as unknown as PageEditor
  host = document.createElement('div')
  document.body.append(host)
  editor.mount(host)
  return editor
}

afterEach(() => {
  host?.remove()
  host = null
})

describe('insertMention', () => {
  it('puts the mention at the cursor, followed by a space', () => {
    const editor = editorWith('See ')
    const block = editor.document[0]!
    editor.setTextCursorPosition(block, 'end')
    insertMention(editor, block.id, PAGE)
    expect(editor.document[0]!.content).toEqual([
      { type: 'text', text: 'See ', styles: {} },
      { type: 'pageMention', props: { pageId: PAGE } },
      { type: 'text', text: ' ', styles: {} },
    ])
  })

  it('puts it at the end of the block the menu was opened in when the cursor has moved on', () => {
    const editor = editorWith('First', 'Second')
    const [first, second] = editor.document
    editor.setTextCursorPosition(second!, 'end')
    insertMention(editor, first!.id, PAGE)
    expect(editor.document[1]!.content).toEqual([{ type: 'text', text: 'Second', styles: {} }])
    expect(editor.document[0]!.content).toEqual([
      { type: 'text', text: 'First', styles: {} },
      { type: 'pageMention', props: { pageId: PAGE } },
      { type: 'text', text: ' ', styles: {} },
    ])
  })

  it('leaves the text alone when the block is gone', () => {
    const editor = editorWith('Only')
    insertMention(editor, 'gone', PAGE)
    expect(editor.document).toHaveLength(1)
    expect(editor.document[0]!.content).toEqual([{ type: 'text', text: 'Only', styles: {} }])
  })
})

describe('dropSlash', () => {
  it('takes the slash the menu leaves out of the text before the cursor, and only that', () => {
    const editor = editorWith('Plan /', 'Keep /')
    editor.setTextCursorPosition(editor.document[0]!, 'end')
    dropSlash(editor)
    expect(editor.document[0]!.content).toEqual([{ type: 'text', text: 'Plan ', styles: {} }])
    // Nothing to take out: the text stays.
    dropSlash(editor)
    expect(editor.document[0]!.content).toEqual([{ type: 'text', text: 'Plan ', styles: {} }])
    expect(editor.document[1]!.content).toEqual([{ type: 'text', text: 'Keep /', styles: {} }])
  })
})
