import { expect, it } from 'vitest'
import { isEmojiOnly } from './data'

const custom = new Map([[':parrot:', {}]])

it.each(['🎉', '👍🏽 👨‍👩‍👧', '❤️', '🇮🇹🎉', ':parrot:', ' :parrot: 🎉 '])('draws %s large', (body) => {
  expect(isEmojiOnly(body, custom)).toBe(true)
})

it.each(['', '  ', 'ok 🎉', '12', ':unknown:', '#', '🎉'.repeat(60)])(
  'keeps %j as text',
  (body) => {
    expect(isEmojiOnly(body, custom)).toBe(false)
  },
)
