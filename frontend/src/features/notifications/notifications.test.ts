import { describe, expect, it } from 'vitest'
import { KNOWN, kindOf } from './kinds'
import { unreadSplit } from './api'
import en from './locales/en.json'
import itTranslations from './locales/it.json'

describe('kindOf', () => {
  it('knows the kinds of the server and treats new ones as other', () => {
    expect(kindOf('mention')).toBe('mention')
    expect(kindOf('thread_reply')).toBe('thread_reply')
    expect(kindOf('claude_code_tasks')).toBe('claude_code_tasks')
    expect(kindOf('meeting_prep')).toBe('meeting_prep')
    expect(kindOf('something_new')).toBe('other')
  })

  it.each([en, itTranslations])('has both sentences for each kind', ({ kinds: translations }) => {
    const kinds = translations as Record<string, string>
    for (const kind of [...KNOWN, 'other']) {
      // One that sums up many things says how many, never where.
      if (kind === 'invited_assignments' || kind === 'invited_mentions') {
        expect(kinds[`${kind}_one`]).toBeTruthy()
        expect(kinds[`${kind}_other`]).toBeTruthy()
        continue
      }
      expect(kinds[kind], kind).toBeTruthy()
      expect(kinds[`${kind}_place`], `${kind}_place`).toBeTruthy()
    }
  })
})

describe('unreadSplit', () => {
  const counts = {
    total: 7,
    workspaces: [
      { workspace_id: 'a', unread: 4 },
      { workspace_id: 'b', unread: 3 },
    ],
  }

  it('separates this workspace from the others', () => {
    expect(unreadSplit(counts, 'a')).toEqual({ here: 4, elsewhere: 3 })
    expect(unreadSplit(counts, 'c')).toEqual({ here: 0, elsewhere: 7 })
  })

  it('is null until the server has answered', () => {
    expect(unreadSplit(undefined, 'a')).toBeNull()
  })
})
