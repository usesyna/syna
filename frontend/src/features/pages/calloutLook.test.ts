import { describe, expect, it } from 'vitest'
import { CALLOUT_ICONS, calloutLook } from './calloutLook'

describe('calloutLook', () => {
  it('follows the tone while nothing is chosen', () => {
    expect(calloutLook({ tone: 'warning' })).toMatchObject({ icon: 'alert', color: 'amber' })
    expect(calloutLook({})).toMatchObject({ icon: 'note', color: 'gray' })
  })

  it('shows the chosen icon and colour over the tone', () => {
    const look = calloutLook({ tone: 'note', icon: 'idea', color: 'blue' })
    expect(look.Icon).toBe(CALLOUT_ICONS.idea)
    expect(look.box.background).toBe('var(--color-info-soft)')
  })

  it('uses the success colour for a chosen green and the secondary one for a decision', () => {
    // Under another palette the secondary colour is not green: the two must not be mixed up.
    expect(calloutLook({ tone: 'note', color: 'green' }).box.background).toBe(
      'var(--color-success-soft)',
    )
    expect(calloutLook({ tone: 'decision', color: 'green' }).accent.color).toBe(
      'var(--color-success-text)',
    )
    expect(calloutLook({ tone: 'decision' }).box.background).toBe('var(--color-secondary-soft)')
    expect(calloutLook({ tone: 'decision' }).accent.color).toBe('var(--color-secondary-text)')
  })

  it('ignores a choice it does not know', () => {
    expect(calloutLook({ tone: 'sparkle', icon: 'x', color: 'pink' })).toMatchObject({
      tone: 'note',
      icon: 'note',
      color: 'gray',
    })
  })
})
