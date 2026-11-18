import { describe, expect, it } from 'vitest'
import { numberCitations, readReply } from './replies'

const A = '15d345bf-a60d-4dad-a60c-fb30f60fdef4'
const B = '2c0f4e57-8f43-4a32-9d4c-0a3c9b3e2f11'

describe('readReply', () => {
  it('reads an answer and its numbered sources', () => {
    const body = `Version 3.0 ships on March 3 [[memory:${A}]].\n\nSources:\n1. [[memory:${A}]]\n2. [[memory:${B}]]`
    expect(readReply(body)).toEqual({
      outcome: 'answered',
      text: `Version 3.0 ships on March 3 [[memory:${A}]].`,
      sources: [
        { number: 1, itemId: A },
        { number: 2, itemId: B },
      ],
    })
  })

  it('reads the sources found when no answer could be written', () => {
    const body = `I could not write an answer, but these sources look relevant:\n\n1. [[memory:${A}]]`
    expect(readReply(body)).toEqual({
      outcome: 'sources_only',
      sources: [{ number: 1, itemId: A }],
    })
  })

  it('knows every fixed reply of the server by its words', () => {
    // backend/src/syna/messaging/assistant.py, REPLIES
    const fixed = {
      not_covered:
        'I could not find anything about this in what everyone in this conversation can access, so I would rather not guess.',
      no_model:
        'I cannot answer yet: no language model is set up for this workspace. An admin can add one in the workspace settings, under Models.',
      provider_error:
        'I could not reach the language model just now. Please ask again in a moment.',
      over_budget:
        'I have answered as many questions as this workspace allows for today. Please ask again tomorrow.',
      no_responder: 'Answers are not available on this server yet.',
      empty: 'What would you like to know? Mention me together with your question.',
      above_ceiling:
        'I cannot answer in this conversation: its confidentiality level is above what this workspace allows to be sent to a language model.',
      sources_changed:
        'I cannot answer in this conversation: who reads it, or what they can access, changed while I was answering. Please ask again.',
    }
    for (const [outcome, sentence] of Object.entries(fixed)) {
      expect(readReply(sentence)).toEqual({ outcome })
    }
  })

  it('shows anything else as it was written', () => {
    expect(readReply('Something new.')).toEqual({ outcome: null })
    expect(readReply('An answer.\n\nSources:\nnot a list')).toEqual({ outcome: null })
  })
})

describe('numberCitations', () => {
  it('writes each citation as its number, and leaves one without a number', () => {
    const other = '9b1d2f3e-1111-4a22-8b33-444455556666'
    expect(
      numberCitations(`Ships March 3 [[memory:${A}]] or later [[memory:${other}]].`, [
        { number: 1, itemId: A },
      ]),
    ).toBe(`Ships March 3[1](syna:source/${A}) or later [[memory:${other}]].`)
  })

  it('sets several citations in a row against the word, with the full stop right after', () => {
    const sources = [
      { number: 1, itemId: A },
      { number: 2, itemId: B },
    ]
    const both = `[1](syna:source/${A})[2](syna:source/${B})`
    expect(numberCitations(`Ships March 3 [1, 2].`, sources)).toBe(`Ships March 3${both}.`)
    expect(numberCitations(`Ships March 3 [[memory:${A}]] [[memory:${B}]].`, sources)).toBe(
      `Ships March 3${both}.`,
    )
    expect(numberCitations(`Ships March 3 [1, 4].`, sources)).toBe(`Ships March 3 [1, 4].`)
    expect(numberCitations(`Ships now! [[memory:${A}]]`, sources)).toBe(
      `Ships now\\![1](syna:source/${A})`,
    )
  })
})
