import { expect, it } from 'vitest'
import { choicesOf } from './choices'

it('tells apart two people with the same name by their email', () => {
  const members = [
    { user_id: 'a', name: 'Andrea Rossi', email: 'reader@example.com' },
    { user_id: 'b', name: 'Andrea Rossi', email: 'support@example.com' },
    { user_id: 'c', name: 'Maya Lindqvist', email: 'maya@example.com' },
  ]
  expect(choicesOf(members, undefined).map((person) => person.label)).toEqual([
    'Andrea Rossi (reader@example.com)',
    'Andrea Rossi (support@example.com)',
    'Maya Lindqvist',
  ])
})
