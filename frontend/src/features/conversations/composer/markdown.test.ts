import { describe, expect, it } from 'vitest'
import { blocksToMarkdown, markdownToBlocks, markdownToInline, mentionedUsers } from './markdown'
import type { Block } from './markdown'

const USER = '0b6f3d1e-2a4c-4c1e-9f7a-1d2e3f4a5b6c'
const PAGE = '1c7f3d1e-2a4c-4c1e-9f7a-1d2e3f4a5b6c'

const text = (value: string, styles = {}) => ({ type: 'text' as const, text: value, styles })
const paragraph = (...content: Block['content']): Block => ({ type: 'paragraph', content })

describe('blocksToMarkdown', () => {
  it('writes styles, links and references', () => {
    const markdown = blocksToMarkdown([
      paragraph(
        text('Ask '),
        { type: 'userMention', props: { userId: USER } },
        text(' about '),
        text('the plan', { bold: true }),
        text(' in '),
        { type: 'pageMention', props: { pageId: PAGE } },
        text(', run '),
        text('make test', { code: true }),
        text(' and read '),
        { type: 'link', href: 'https://example.com/a', content: [text('this')] },
      ),
    ])
    expect(markdown).toBe(
      `Ask [[user:${USER}]] about **the plan** in [[page:${PAGE}]], run \`make test\` and read [this](https://example.com/a)`,
    )
  })

  it('escapes what people type so that it stays text', () => {
    expect(blocksToMarkdown([paragraph(text('a_b *c* [x] 2*3'))])).toBe(
      'a\\_b \\*c\\* \\[x\\] 2\\*3',
    )
    expect(blocksToMarkdown([paragraph(text('# not a heading'))])).toBe('\\# not a heading')
    expect(blocksToMarkdown([paragraph(text('1. not a list'))])).toBe('1\\. not a list')
  })

  it('keeps spaces outside of style markers', () => {
    expect(blocksToMarkdown([paragraph(text(' bold ', { bold: true }), text('x'))])).toBe(
      ' **bold** x',
    )
  })

  it('writes lists, quotes and code, and trims empty lines around', () => {
    const markdown = blocksToMarkdown([
      paragraph(),
      paragraph(text('Steps:')),
      { type: 'numberedListItem', content: [text('one')] },
      { type: 'numberedListItem', content: [text('two')] },
      { type: 'bulletListItem', content: [text('note')] },
      { type: 'quote', content: [text('quoted')] },
      { type: 'codeBlock', content: [text('const a = 1\nconst b = a * 2')] },
      paragraph(),
    ])
    expect(markdown).toBe(
      [
        'Steps:',
        '',
        '1. one',
        '2. two',
        '',
        '- note',
        '',
        '> quoted',
        '',
        '```',
        'const a = 1',
        'const b = a * 2',
        '```',
      ].join('\n'),
    )
  })

  it('is empty when nothing was written', () => {
    expect(blocksToMarkdown([paragraph(), paragraph(text('  '))])).toBe('')
  })
})

describe('markdownToBlocks', () => {
  it('reads back what the composer writes', () => {
    const blocks: Block[] = [
      paragraph(
        text('Hi '),
        { type: 'userMention', props: { userId: USER } },
        text(', see '),
        text('this', { italic: true }),
        text(' and '),
        text('that', { bold: true, strike: true }),
        text(' (a_b)'),
      ),
      { type: 'bulletListItem', content: [text('first')] },
      { type: 'bulletListItem', content: [text('second')] },
      { type: 'codeBlock', content: [text('x = 1')] },
      paragraph(text('line one\nline two')),
    ]
    const back = markdownToBlocks(blocksToMarkdown(blocks))
    expect(blocksToMarkdown(back)).toBe(blocksToMarkdown(blocks))
    expect(back[0]!.content).toEqual(blocks[0]!.content)
    expect(back[4]!.content).toEqual([text('line one\nline two')])
  })

  it('reads broadcasts and leaves unknown markup as text', () => {
    expect(markdownToInline('[[here]] look <b>x</b>')).toEqual([
      { type: 'broadcastMention', props: { kind: 'here' } },
      text(' look <b>x</b>'),
    ])
    expect(markdownToInline('snake_case_name')).toEqual([text('snake_case_name')])
  })
})

describe('mentionedUsers', () => {
  it('lists the people mentioned, once', () => {
    expect(
      mentionedUsers([
        paragraph({ type: 'userMention', props: { userId: USER } }),
        { type: 'bulletListItem', content: [{ type: 'userMention', props: { userId: USER } }] },
      ]),
    ).toEqual([USER])
  })
})

describe('whiteboard references', () => {
  const BOARD = '2d8f3d1e-2a4c-4c1e-9f7a-1d2e3f4a5b6c'

  it('are written and read back as a whiteboard mention', () => {
    const inline = [
      text('See '),
      { type: 'whiteboardMention' as const, props: { whiteboardId: BOARD } },
    ]
    const markdown = blocksToMarkdown([paragraph(...inline)])
    expect(markdown).toBe(`See [[whiteboard:${BOARD}]]`)
    expect(markdownToInline(markdown)).toEqual(inline)
  })
})
