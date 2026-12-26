import { BlockNoteEditor } from '@blocknote/core'
import { expect, it } from 'vitest'
import { insertSnippet, snippetPreview } from './insert'

const editorWith = (text: string) => {
  const editor = BlockNoteEditor.create({
    initialContent: [{ type: 'paragraph', content: text }],
  })
  editor.setTextCursorPosition(editor.document[0]!, 'end')
  return editor
}
const texts = (editor: BlockNoteEditor) =>
  editor.document.map((block) => [
    block.type,
    (block.content as { text: string }[]).map((part) => part.text).join(''),
  ])

it('puts one line in the text, and more of them below it or in place of an empty line', () => {
  const editor = editorWith('Hello ')
  insertSnippet(editor, editor.tryParseMarkdownToBlocks('see **you**'))
  expect(texts(editor)[0]).toEqual(['paragraph', 'Hello see you'])

  const list = editor.tryParseMarkdownToBlocks('- one\n- two')
  insertSnippet(editor, list)
  expect(texts(editor).slice(0, 3)).toEqual([
    ['paragraph', 'Hello see you'],
    ['bulletListItem', 'one'],
    ['bulletListItem', 'two'],
  ])

  const blank = editorWith('')
  insertSnippet(blank, blank.tryParseMarkdownToBlocks('- one\n- two'))
  expect(texts(blank)[0]).toEqual(['bulletListItem', 'one'])
})

it('previews the text without its marks', () => {
  expect(snippetPreview('# Hello\n\n- **All** of `you`')).toBe('Hello All of you')
})
