interface InsertedBlock {
  id?: string
  type?: string
  content?: unknown
}

/** What both editors, of pages and of messages, offer to put blocks where the cursor is. */
interface Target {
  getTextCursorPosition: () => { block: { id: string; type: string; content?: unknown } }
  insertInlineContent: (content: never) => void
  replaceBlocks: (remove: never, insert: never) => { insertedBlocks: { id: string }[] }
  insertBlocks: (blocks: never, reference: never, placement: 'after') => { id: string }[]
  setTextCursorPosition: (block: never, placement: 'end') => void
}

/** Puts a snippet at the cursor: one line goes into the text, more go in place of an empty line or below. */
export function insertSnippet(target: unknown, blocks: InsertedBlock[]): void {
  const editor = target as Target
  const [first] = blocks
  if (!first) return
  if (blocks.length === 1 && first.type === 'paragraph') {
    editor.insertInlineContent(first.content as never)
    return
  }
  const { block } = editor.getTextCursorPosition()
  const empty =
    block.type === 'paragraph' && Array.isArray(block.content) && block.content.length === 0
  const inserted = empty
    ? editor.replaceBlocks([block.id] as never, blocks as never).insertedBlocks
    : editor.insertBlocks(blocks as never, block.id as never, 'after')
  const last = inserted.at(-1)
  if (last) editor.setTextCursorPosition(last.id as never, 'end')
}

/** The beginning of the text, on one line and without its marks, to tell snippets apart. */
export function snippetPreview(body: string): string {
  return body
    .slice(0, 200)
    .replace(/^\s*[-*+]\s+/gm, '')
    .replace(/[*_`#>~]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}
