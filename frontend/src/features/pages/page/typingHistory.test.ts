import { describe, expect, it } from 'vitest'
import { TypingHistory } from './typingHistory'
import type { FieldState } from './typingHistory'

const at = (value: string, start = value.length, end = start): FieldState => ({
  value,
  start,
  end,
})

/** Types `text` letter by letter at the end of `value`, as the field reports it. */
function type(history: TypingHistory, value: string, text: string): string {
  for (const letter of text) {
    history.before('insertText', at(value))
    value += letter
    history.after('insertText', value.length)
  }
  return value
}

describe('TypingHistory', () => {
  it('undoes and redoes a run of typing in one step', () => {
    const history = new TypingHistory()
    const value = type(history, 'Quarterly plan', ' draft')
    expect(history.undo(at(value))).toEqual(at('Quarterly plan'))
    expect(history.undo(at('Quarterly plan'))).toBeNull()
    expect(history.redo(at('Quarterly plan'))).toEqual(at('Quarterly plan draft'))
    expect(history.redo(at(value))).toBeNull()
  })

  it('ends a run when the caret moves, the kind of edit changes or it is paused', () => {
    const history = new TypingHistory()
    let value = type(history, 'Plan', ' one')
    // The caret moved to the start before the next letter.
    history.before('insertText', at(value, 0))
    value = `A${value}`
    history.after('insertText', 1)
    history.before('deleteContentBackward', at(value, 1))
    value = value.slice(1)
    history.after('deleteContentBackward', 0)
    history.pause()
    value = type(history, value, '!')

    expect(history.undo(at(value))).toEqual(at('Plan one'))
    expect(history.undo(at('Plan one'))).toEqual(at('APlan one', 1))
    expect(history.undo(at('APlan one', 1))).toEqual(at('Plan one', 0))
    expect(history.undo(at('Plan one', 0))).toEqual(at('Plan'))
    expect(history.undo(at('Plan'))).toBeNull()
  })

  it('makes a paste a step of its own, and a new edit forgets what was undone', () => {
    const history = new TypingHistory()
    history.before('insertFromPaste', at('Plan'))
    history.after('insertFromPaste', 9)
    history.before('insertText', at('Plan 2026'))
    history.after('insertText', 10)
    expect(history.undo(at('Plan 2026!'))).toEqual(at('Plan 2026'))
    history.before('insertText', at('Plan 2026'))
    history.after('insertText', 10)
    expect(history.redo(at('Plan 2026?'))).toBeNull()
    expect(history.undo(at('Plan 2026?'))).toEqual(at('Plan 2026'))
    expect(history.undo(at('Plan 2026'))).toEqual(at('Plan'))
  })

  it('forgets everything once cleared', () => {
    const history = new TypingHistory()
    const value = type(history, 'Plan', 's')
    history.clear()
    expect(history.undo(at(value))).toBeNull()
  })
})
