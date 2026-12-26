import { BlockNoteEditor } from '@blocknote/core'
import { expect, test } from 'vitest'
import { markdownToBlocks } from '@/features/conversations/composer/markdown'
import { snippetSchema } from './schema'
import { type SnippetBlock, snippetForMessage, snippetMarkdown } from './text'

function kept(body: string): string {
  const editor = BlockNoteEditor.create({ schema: snippetSchema })
  return snippetMarkdown(
    editor.tryParseMarkdownToBlocks(body) as unknown as SnippetBlock[],
    (blocks) => editor.blocksToMarkdownLossy(blocks as never),
  )
}

test.each([
  'Hello **Ada**, see [the plan](https://example.com/a_b)',
  'Thanks,\\\nAda',
  '## Next\n\n* one\n  * two\n\n1. first\n\n* [ ] to do\n* [x] done\n\n> said\n\n`a_b`',
  'Hello \\<name>, a\\_b\\_c and 2 \\* 3',
  '\\- not a list\n\n1\\. nor this\n\n\\# nor a title',
  '```js\nlet a_b = "<p>"\n```',
])('a snippet is the same after it is opened and saved: %s', (body) => {
  expect(kept(body)).toBe(body)
})

test('what was written on two lines stays on two lines', () => {
  expect(kept('Thanks\nAda')).toBe('Thanks\\\nAda')
})

test('a message gets bold lines for titles and signs for the boxes to tick', () => {
  const body = snippetForMessage('## Next **steps**\n\n* [ ] call\n* [x] mail\n\n```\n# code\n```')
  expect(body).toBe('**Next steps**\n\n* ☐ call\n* ☑ mail\n\n```\n# code\n```')
  expect(markdownToBlocks(body).map((block) => block.type)).toEqual([
    'paragraph',
    'bulletListItem',
    'bulletListItem',
    'codeBlock',
  ])
})
