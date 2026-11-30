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

  it('ignores a choice it does not know', () => {
    expect(calloutLook({ tone: 'sparkle', icon: 'x', color: 'pink' })).toMatchObject({
      tone: 'note',
      icon: 'note',
      color: 'gray',
    })
  })
})
