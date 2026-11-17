import { describe, expect, it } from 'vitest'
import { blocksToMarkdown, markdownToBlocks } from './markdown'
import type { Block, Inline } from './markdown'
import { mayAskSyna, withTypedSyna } from './syna'

const text = (value: string, styles = {}) => ({ type: 'text' as const, text: value, styles })
const paragraph = (...content: Inline[]): Block => ({ type: 'paragraph', content })
const sent = (blocks: Block[]) => blocksToMarkdown(withTypedSyna(blocks))

describe('withTypedSyna', () => {
  it('turns "@Syna" typed in full into the mention, in any case', () => {
    expect(sent([paragraph(text('@Syna when does 3.0 ship?'))])).toBe(
      '[[syna]] when does 3.0 ship?',
    )
    expect(sent([paragraph(text('hey @syna, ciao'))])).toBe('hey [[syna]], ciao')
    expect(sent([paragraph(text('ask @SYNA.'))])).toBe('ask [[syna]].')
    expect(sent([{ type: 'bulletListItem', content: [text('(@Syna) what now')] }])).toBe(
      '- ([[syna]]) what now',
    )
  })

  it('leaves words that only look like it', () => {
    for (const value of [
      'mail team@syna.example',
      'see @synapse',
      'visit @syna.example now',
      'path/@syna',
      'Syna alone',
    ]) {
      expect(sent([paragraph(text(value))])).toBe(blocksToMarkdown([paragraph(text(value))]))
    }
  })

  it('leaves inline code, code blocks and links as they were typed', () => {
    expect(sent([paragraph(text('@Syna', { code: true }))])).toBe('`@Syna`')
    expect(sent([{ type: 'codeBlock', content: [text('@Syna hi')] }])).toBe('```\n@Syna hi\n```')
    const link: Inline = { type: 'link', href: 'https://x.example', content: [text('@Syna')] }
    expect(sent([paragraph(link)])).toBe('[@Syna](https://x.example)')
  })

  it('keeps a message that already mentions Syna through the menu as it is', () => {
    const blocks = [paragraph({ type: 'synaMention', props: {} }, text(' and @Syna again'))]
    expect(sent(blocks)).toBe('[[syna]] and @Syna again')
  })
})

describe('the mention in the composer', () => {
  it('is written as the reference the server answers, and read back to edit', () => {
    const blocks = [paragraph({ type: 'synaMention', props: {} }, text(' hello'))]
    const body = blocksToMarkdown(blocks)
    expect(body).toBe('[[syna]] hello')
    expect(markdownToBlocks(body)).toEqual(blocks)
  })

  it('is offered to members, never to guests nor while editing', () => {
    expect(mayAskSyna({ role: 'viewer' }, false)).toBe(true)
    expect(mayAskSyna({ role: 'guest' }, false)).toBe(false)
    expect(mayAskSyna({ role: 'owner' }, true)).toBe(false)
  })
})
