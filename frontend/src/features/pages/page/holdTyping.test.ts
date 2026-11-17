import { afterEach, describe, expect, it } from 'vitest'
import { holdTyping } from './holdTyping'

function press(key: string) {
  window.dispatchEvent(new KeyboardEvent('keydown', { key, cancelable: true }))
}

describe('holdTyping', () => {
  afterEach(() => document.body.replaceChildren())

  it('takes the keys away from the field that had them and gives them back', () => {
    const title = document.createElement('textarea')
    document.body.append(title)
    title.focus()
    const release = holdTyping()
    expect(document.activeElement).not.toBe(title)
    for (const key of ['#', ' ', 'O', 'x', 'Backspace', 'k']) press(key)
    expect(release()).toBe('# Ok')
    // Released: later keys are no longer kept.
    press('z')
    expect(release()).toBe('# Ok')
  })
})
