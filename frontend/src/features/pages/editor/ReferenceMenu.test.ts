import { expect, it } from 'vitest'
import type { Schemas } from '@/api/client'
import { invitedReferences, personReferences } from './ReferenceMenu'

function member(user_id: string, name: string, email: string): Schemas['MemberOut'] {
  return { user_id, name, email, account_active: true, status: 'active' } as Schemas['MemberOut']
}

it('lists two people with the same name with their emails, and finds one by email', () => {
  const members = [
    member('first', 'Daniel Okafor', 'daniel@example.com'),
    member('second', 'Daniel Okafor', 'reader@example.com'),
    member('third', 'Maya Chen', 'maya@example.com'),
  ]

  expect(
    personReferences(members, 'Daniel', 'People').map(({ id, title, place }) => [id, title, place]),
  ).toEqual([
    ['first', 'Daniel Okafor', 'daniel@example.com'],
    ['second', 'Daniel Okafor', 'reader@example.com'],
  ])
  expect(personReferences(members, 'reader@', 'People').map(({ id }) => id)).toEqual(['second'])
})

it('lists people invited by address, as people of their own group', () => {
  const waiting = [
    { id: 'a', state: 'pending' as const, email: 'luca@partner.example', user_id: null },
    { id: 'b', state: 'pending' as const, email: 'nina@partner.example', user_id: null },
  ]
  expect(
    invitedReferences(waiting, 'LUCA', 'Invited').map(({ target, id, title, group }) => [
      target,
      id,
      title,
      group,
    ]),
  ).toEqual([['person', 'a', 'luca@partner.example', 'Invited']])
})
