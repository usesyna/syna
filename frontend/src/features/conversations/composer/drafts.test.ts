import { expect, it, vi } from 'vitest'
import { findDraft, hasDraft, mergedDraftKey, writeDraft } from './drafts'

it('keeps one draft for the participants and avoids reopening old workspace drafts after sending', () => {
  const now = vi.spyOn(Date, 'now').mockReturnValue(100)
  try {
    const key = mergedDraftKey('me', ['me', 'peer'])
    expect(key).toBe(mergedDraftKey('me', ['peer', 'me']))
    writeDraft('source-a', { blocks: ['older draft'], attachments: [] })
    now.mockReturnValue(200)
    writeDraft('source-b', { blocks: ['latest draft'], attachments: [] })
    expect(findDraft(key, ['source-a', 'source-b'])).toMatchObject({
      source: 'source-b',
      draft: { blocks: ['latest draft'] },
    })
    writeDraft(key, { blocks: ['latest draft with edits'], attachments: [] }, true)
    expect(findDraft(key, ['source-a', 'source-b'])?.draft.blocks).toEqual([
      'latest draft with edits',
    ])
    writeDraft(key, null, true)
    expect(hasDraft(key)).toBe(false)
    expect(findDraft(key, ['source-a', 'source-b'])).toBeNull()
    expect(hasDraft('source-a')).toBe(true)
    expect(hasDraft('source-b')).toBe(true)
  } finally {
    now.mockRestore()
    localStorage.clear()
  }
})
