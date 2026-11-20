import { describe, expect, it } from 'vitest'
import type { AskProposal } from './api'
import { diffHunks, lineDiff, resultLink, updatedMarkdown } from './proposals'

const applied = (tool: string, result: Record<string, unknown>) =>
  ({ tool, status: 'applied', result }) as unknown as AskProposal

describe('proposals', () => {
  it('folds long unchanged stretches of a diff', () => {
    const before = ['a', 'b', 'c', 'd', 'e', 'f', 'g'].join('\n')
    const after = ['a', 'b', 'c', 'd', 'e', 'f', 'G'].join('\n')
    expect(diffHunks(lineDiff(before, after))).toEqual([
      { kind: 'skipped', count: 4 },
      { kind: 'same', text: 'e' },
      { kind: 'same', text: 'f' },
      { kind: 'removed', text: 'g' },
      { kind: 'added', text: 'G' },
    ])
  })

  it('adds the text at the end of the page when it appends', () => {
    const proposal = {
      arguments: { markdown: 'New line', mode: 'append' },
      preview: { current_markdown: 'Old' },
    } as unknown as AskProposal
    expect(updatedMarkdown(proposal)).toBe('Old\n\nNew line')
  })

  it('links to what an applied proposal wrote', () => {
    expect(
      resultLink(
        applied('create_rows', {
          rows: [{ id: 'r1', uri: 'syna://page/0d0d1c4e-6a52-4c8e-9f8b-0b8c3b5b8a11' }],
        }),
      ),
    ).toEqual({ kind: 'item', href: '/pages/0d0d1c4e-6a52-4c8e-9f8b-0b8c3b5b8a11' })
    expect(
      resultLink(
        applied('create_whiteboard', {
          uri: 'syna://whiteboard/0d0d1c4e-6a52-4c8e-9f8b-0b8c3b5b8a11',
        }),
      ),
    ).toEqual({ kind: 'item', href: '/whiteboards/0d0d1c4e-6a52-4c8e-9f8b-0b8c3b5b8a11' })
    expect(
      resultLink(applied('post_message', { message: { id: 'm1', conversation_id: 'c9' } })),
    ).toEqual({ kind: 'conversation', conversationId: 'c9', messageId: 'm1' })
    expect(resultLink(applied('trash_page', { in_trash: true }))).toBeNull()
  })
})
