/** The text of a field and its selection. */
export interface FieldState {
  value: string
  start: number
  end: number
}

/** What an input event does, for telling whether it goes on with the run before it. */
function kindOf(inputType: string): string | null {
  if (inputType === 'insertText' || inputType === 'insertCompositionText') return 'type'
  if (inputType === 'deleteContentBackward' || inputType === 'deleteContentForward') {
    return inputType
  }
  // Pasting, dropping, cutting, deleting a word: a step of its own.
  return null
}

/**
 * The undo history of a plain text field, in runs: letters typed one after the other are
 * one step, and so are backspaces in a row; moving the caret, another kind of edit or an
 * undo ends the run. The browser keeps a history of its own, but it also ends a run when
 * the page changes some text elsewhere (a save indicator, a person arriving), so a title
 * typed while the page saves would be taken back a few letters at a time.
 */
export class TypingHistory {
  private undos: FieldState[] = []
  private redos: FieldState[] = []
  // Where the caret ended after the last edit of an open run, and what that edit was.
  private run: { kind: string; caret: number } | null = null

  /** Before an edit: `state` is the field as it was. */
  before(inputType: string, state: FieldState) {
    const kind = kindOf(inputType)
    const goesOn =
      kind !== null &&
      this.run?.kind === kind &&
      state.start === state.end &&
      state.start === this.run.caret
    if (!goesOn) {
      this.undos.push(state)
      this.redos = []
    }
  }

  /** After an edit: where the caret is now. */
  after(inputType: string, caret: number) {
    const kind = kindOf(inputType)
    this.run = kind === null ? null : { kind, caret }
  }

  /** Ends the run: the next edit is a step of its own. */
  pause() {
    this.run = null
  }

  /** The state to go back to from `current`, or null when there is nothing to undo. */
  undo(current: FieldState): FieldState | null {
    const state = this.undos.pop()
    if (!state) return null
    this.redos.push(current)
    this.run = null
    return state
  }

  /** The state undone last, or null when there is nothing to redo. */
  redo(current: FieldState): FieldState | null {
    const state = this.redos.pop()
    if (!state) return null
    this.undos.push(current)
    this.run = null
    return state
  }

  /** Forgets everything: the text was replaced from elsewhere. */
  clear() {
    this.undos = []
    this.redos = []
    this.run = null
  }
}
