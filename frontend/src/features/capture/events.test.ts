import { expect, it, vi } from 'vitest'
import { beginCapture, onOpenQuickCapture, openQuickCapture } from './events'

it('begins once the dialog has a place, and only once', () => {
  beginCapture('voice')
  const opened = vi.fn()
  const stop = onOpenQuickCapture(opened)
  expect(opened.mock.calls).toEqual([[{ what: 'voice' }]])
  openQuickCapture()
  expect(opened).toHaveBeenLastCalledWith(null)
  beginCapture('photo')
  expect(opened).toHaveBeenLastCalledWith({ what: 'photo' })
  stop()
})
