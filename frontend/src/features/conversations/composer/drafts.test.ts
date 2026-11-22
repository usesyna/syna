import { afterEach, expect, it, vi } from 'vitest'
import {
  draftKey,
  findDraft,
  findMergedDraft,
  hasDraft,
  legacyMergedDraftKey,
  mergedDraftKey,
  readDraft,
  removeRestoredDraft,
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

it('chooses the newest owned workspace draft and leaves the older file available', () => {
  const now = vi.spyOn(Date, 'now').mockReturnValue(100)
  const me = 'me'
  const key = mergedDraftKey(me, 'thread')
  const sources = ['source-a', 'source-b']
  const older = draftKey(me, 'source-a')
  const newer = draftKey(me, 'source-b')
  writeDraft(older, { blocks: ['older draft'], attachments: [file('a-file')] })
  now.mockReturnValue(200)
  writeDraft(newer, { blocks: ['newer draft'], attachments: [file('b-file')] })

  const thread = { key, me, sources, legacyKeys: [] }
  const restored = findMergedDraft(thread)!
  expect(restored.source).toBe(newer)
  writeDraft(key, restored.draft)
  expect(removeRestoredDraft(restored)).toBe(true)
  expect(hasDraft(newer)).toBe(false)

  writeDraft(key, null)
  expect(findMergedDraft(thread)).toMatchObject({
    source: older,
    draft: { blocks: ['older draft'], attachments: [file('a-file')] },
  })
})

it('ignores the old empty marker when an unsent workspace draft remains', () => {
  const legacy = legacyMergedDraftKey('me', ['me', 'peer'])
  localStorage.setItem(`syna.draft.${legacy}`, 'null')
  const source = draftKey('me', 'source-a')
  writeDraft(source, { blocks: ['still unsent'], attachments: [file('a-file')] })
  expect(findDraft(mergedDraftKey('me', 'thread'), [legacy, source])?.draft.blocks).toEqual([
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
  writeDraft(key, restored.draft)
  removeRestoredDraft(restored)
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

it('ignores ownerless keys and other accounts when looking up merged draft sources', () => {
  const content = { blocks: ['private draft'], attachments: [file('private-file')] }
  const legacy = legacyMergedDraftKey('first', ['first', 'second'])
  writeDraft('source-a', content)
  writeDraft(draftKey('first', 'source-a'), content)
  writeDraft(legacy, content)

  expect(
    findMergedDraft({
      key: mergedDraftKey('second', 'group:stable'),
      me: 'second',
      sources: ['source-a'],
      legacyKeys: [legacyMergedDraftKey('second', ['first', 'second'])],
    }),
  ).toBeNull()
  expect(
    findMergedDraft({
      key: mergedDraftKey('first', 'group:stable'),
      me: 'first',
      sources: ['source-a'],
      legacyKeys: [legacy],
    })?.draft,
  ).toMatchObject(content)
  expect(readDraft('source-a')).toMatchObject(content)
})

it('expires editor drafts and their badges together after 30 days', () => {
  const now = vi.spyOn(Date, 'now').mockReturnValue(100)
  const key = draftKey('me', 'channel')
  writeDraft(key, { blocks: ['draft'], attachments: [] })

  now.mockReturnValue(100 + 30 * 24 * 60 * 60 * 1000)
  expect(hasDraft(key)).toBe(true)
  expect(readDraft(key)?.blocks).toEqual(['draft'])

  now.mockReturnValue(Date.now() + 1)
  expect(hasDraft(key)).toBe(false)
  expect(readDraft(key)).toBeNull()
})
