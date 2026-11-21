import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it } from 'vitest'
import { NEW_QUESTION_ID, useAskShortcut } from './shortcut'

const draft = 'What changed this week?'

function renderShortcut(pathname: string) {
  function AskShortcut() {
    const [question, setQuestion] = useState('')
    useAskShortcut('example')
    return (
      <>
        <textarea
          aria-label="Question"
          id="ask-question"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
        />
        <button id={NEW_QUESTION_ID} onClick={() => setQuestion('')}>
          New question
        </button>
      </>
    )
  }

  render(
    <MemoryRouter initialEntries={[pathname]}>
      <AskShortcut />
    </MemoryRouter>,
  )
  const composer = screen.getByRole('textbox', { name: 'Question' })
  fireEvent.change(composer, { target: { value: draft } })
  return composer
}

describe('Ask shortcut', () => {
  it.each([{ ctrlKey: true }, { metaKey: true }])(
    'focuses the composer and keeps the draft on Ask home with a trailing slash (%j)',
    (modifier) => {
      const composer = renderShortcut('/w/example/ask/')

      fireEvent.keyDown(document, { key: 'j', ...modifier })

      expect(composer).toHaveValue(draft)
      expect(composer).toHaveFocus()
    },
  )

  it('starts a new question from a saved conversation', () => {
    const composer = renderShortcut('/w/example/ask/conversation-id/')

    fireEvent.keyDown(document, { key: 'j', ctrlKey: true })

    expect(composer).toHaveValue('')
  })
})
