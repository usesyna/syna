import { afterEach, expect, it, vi } from 'vitest'
import {
  findDraft,
  findMergedDraft,
  hasDraft,
  legacyMergedDraftKey,
  mergedDraftKey,
  migrateDraft,
  writeDraft,
} from './drafts'

const file = (id: string) => ({
  id,
  file_name: 'draft.txt',
  content_type: 'text/plain',
  size_bytes: 5,
})

afterEach(() => {
  vi.restoreAllMocks()
  localStorage.clear()
})

it('migrates the newest legacy workspace draft and restores the older file after it is sent', () => {
  const now = vi.spyOn(Date, 'now').mockReturnValue(100)
  const key = mergedDraftKey('me', 'thread')
  const sources = ['source-a', 'source-b']
  writeDraft('source-a', { blocks: ['older draft'], attachments: [file('a-file')] })
  now.mockReturnValue(200)
  writeDraft('source-b', { blocks: ['newer draft'], attachments: [file('b-file')] })

  const newest = findDraft(key, sources)!
  expect(newest.source).toBe('source-b')
  migrateDraft(key, newest, newest.source)
  expect(hasDraft('source-b')).toBe(false)
  expect(findDraft(key, sources)?.draft.attachmentOwners).toEqual({ 'b-file': 'source-b' })

  writeDraft(key, null)
  expect(findDraft(key, sources)).toMatchObject({
    source: 'source-a',
    draft: { blocks: ['older draft'], attachments: [file('a-file')] },
  })
})

it('ignores the old empty marker when an unsent workspace draft remains', () => {
  const legacy = legacyMergedDraftKey('me', ['me', 'peer'])
  localStorage.setItem(`syna.draft.${legacy}`, 'null')
  writeDraft('source-a', { blocks: ['still unsent'], attachments: [file('a-file')] })
  expect(findDraft(mergedDraftKey('me', 'thread'), [legacy, 'source-a'])?.draft.blocks).toEqual([
    'still unsent',
  ])
})

it('restores a draft keyed to a lost group source when its file was uploaded to the surviving source', () => {
  const lost = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
  const key = mergedDraftKey('me', 'group:stable')
  const old = mergedDraftKey('me', lost)
  const attachment = file('a-file')
  writeDraft(old, {
    blocks: ['draft opened from the lost source'],
    attachments: [attachment],
    attachmentOwners: { [attachment.id]: 'source-a' },
  })
  writeDraft(mergedDraftKey('someone-else', lost), {
    blocks: ['another account'],
    attachments: [attachment],
    attachmentOwners: { [attachment.id]: 'source-a' },
  })
  const thread = { key, me: 'me', sources: ['source-a'], legacyKeys: [] }
  const restored = findMergedDraft(thread)!
  expect(restored.source).toBe(old)
  migrateDraft(key, restored, 'source-a')
  expect(findMergedDraft(thread)).toMatchObject({
    source: key,
    draft: {
      blocks: ['draft opened from the lost source'],
      attachments: [attachment],
      attachmentOwners: { [attachment.id]: 'source-a' },
    },
  })
  writeDraft(key, null)
  expect(findMergedDraft(thread)).toBeNull()
})
