import { afterEach, expect, it, vi } from 'vitest'
import { draftKey, onDraftArrived, onDraftWritten, readDraft, writeDraft } from './drafts'
import { reconcile } from './draftSync'

const me = 'me'
const at = (time: number) => new Date(time).toISOString()
const content = (text: string) => ({ blocks: [text], attachments: [] })
const NOW = Date.UTC(2026, 11, 24)

afterEach(() => {
  vi.restoreAllMocks()
  localStorage.clear()
})

it('takes the drafts of other devices and sends the newer ones of this one', () => {
  const now = vi.spyOn(Date, 'now').mockReturnValue(NOW)
  const [newer, older, only] = ['a', 'b', 'c'].map((id) => draftKey(me, id)) as [
    string,
    string,
    string,
  ]
  for (const key of [newer, older, only]) writeDraft(key, content('here'))
  now.mockReturnValue(NOW + 5000)
  const arrived = vi.fn()
  const stop = onDraftArrived(arrived)
  const push = reconcile(me, [
    { key: newer, content: content('there'), saved_at: at(NOW - 1000) },
    { key: older, content: content('there'), saved_at: at(NOW + 1000) },
    { key: draftKey('someone', 'a'), content: content('theirs'), saved_at: at(NOW + 1000) },
  ])
  stop()
  expect(push.sort()).toEqual([newer, only].sort())
  expect(readDraft(newer)!.blocks).toEqual(['here'])
  expect(readDraft(older)).toEqual({ ...content('there'), savedAt: NOW + 1000 })
  expect(readDraft(draftKey('someone', 'a'))).toBeNull()
  expect(arrived).toHaveBeenCalledTimes(1)
})

it('forgets a draft sent elsewhere, and does not take back one sent here', () => {
  vi.spyOn(Date, 'now').mockReturnValue(NOW)
  const [there, here] = [draftKey(me, 'a'), draftKey(me, 'b')]
  writeDraft(there, content('sent from the phone'))
  localStorage.setItem('syna.draftsEmptied', JSON.stringify({ [here]: NOW }))
  const push = reconcile(me, [
    { key: there, content: null, saved_at: at(NOW + 1000) },
    { key: here, content: content('sent from here'), saved_at: at(NOW - 1000) },
  ])
  expect(readDraft(there)).toBeNull()
  expect(readDraft(here)).toBeNull()
  expect(push).toEqual([here])
})

it('does not count a draft written again as it was', () => {
  const now = vi.spyOn(Date, 'now').mockReturnValue(NOW)
  const key = draftKey(me, 'a')
  writeDraft(key, content('same'))
  const written = vi.fn()
  const stop = onDraftWritten(written)
  now.mockReturnValue(NOW + 5000)
  writeDraft(key, { attachments: [], blocks: ['same'] })
  expect(readDraft(key)!.savedAt).toBe(NOW)
  expect(written).not.toHaveBeenCalled()
  writeDraft(key, null)
  expect(written).toHaveBeenCalledWith(key, null)
  stop()
})
