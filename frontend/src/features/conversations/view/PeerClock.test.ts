import { expect, test } from 'vitest'
import { clockElsewhere } from './PeerClock'

const evening = new Date('2026-12-24T17:30:00Z')

test('the time of someone elsewhere, with the day when it is another one', () => {
  expect(clockElsewhere(evening, 'Asia/Dubai', 'Europe/Rome', 'it')).toBe('21:30')
  expect(clockElsewhere(evening, 'Asia/Tokyo', 'Europe/Rome', 'it')).toMatch(/venerdì.*02:30/)
})

test('nothing for someone whose clock shows the same', () => {
  expect(clockElsewhere(evening, 'Europe/Rome', 'Europe/Rome', 'it')).toBeNull()
  expect(clockElsewhere(evening, 'Europe/Paris', 'Europe/Rome', 'it')).toBeNull()
})
