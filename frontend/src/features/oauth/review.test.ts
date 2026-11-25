import { describe, expect, it } from 'vitest'
import en from './locales/en.json'
import it_ from './locales/it.json'
import { consentReview } from './review'

describe('consentReview', () => {
  it('says what each choice allows, from the table the backend checks', () => {
    const readOnly = consentReview({ readOnly: true, conversations: false, workspace: null })
    expect(readOnly.can.map((line) => line.key)).toEqual([
      'readEverywhere',
      'ask',
      'members',
      'feedback',
    ])
    expect(readOnly.cannot).toEqual(['beyondYou', 'share', 'changeAnything', 'conversations'])

    const chatting = consentReview({ readOnly: true, conversations: true, workspace: 'Acme' })
    expect(chatting.can).toContainEqual({ key: 'readIn', params: { workspace: 'Acme' } })
    expect(chatting.can.map((line) => line.key)).toContain('readConversations')
    expect(chatting.can.map((line) => line.key)).not.toContain('postConversations')
    expect(chatting.cannot).toEqual([
      'beyondYou',
      'share',
      'changeAnything',
      'postConversations',
      'otherWorkspaces',
    ])

    const writing = consentReview({ readOnly: false, conversations: true, workspace: null })
    expect(writing.can.map((line) => line.key)).toEqual(
      expect.arrayContaining(['write', 'delete', 'postConversations']),
    )
    expect(writing.cannot).toEqual(['beyondYou', 'share'])
  })

  it('has every line in both languages', () => {
    for (const readOnly of [true, false]) {
      for (const conversations of [true, false]) {
        for (const workspace of [null, 'Acme']) {
          const review = consentReview({ readOnly, conversations, workspace })
          for (const line of review.can) {
            expect(en.review.can[line.key]).toBeTruthy()
            expect(it_.review.can[line.key]).toBeTruthy()
          }
          for (const key of review.cannot) {
            expect(en.review.cannot[key]).toBeTruthy()
            expect(it_.review.cannot[key]).toBeTruthy()
          }
        }
      }
    }
  })
})
