import { render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import type { CommentReferences, CommentUser } from './api'
import { CommentBody } from './CommentBody'

vi.mock('@/api/hooks', () => ({ useProjects: () => ({ data: [] }) }))

function show(user: CommentUser) {
  const references: CommentReferences = { users: [user], pages: [], items: [] }
  render(
    <CommentBody
      body={[{ type: 'userMention', attrs: { userId: user.id } }]}
      references={references}
      workspace={{ id: 'w', slug: 'w' } as Workspace}
    />,
  )
}

it('names who is invited, with the state, for who sees the invitations', () => {
  show({ id: 'a', name: 'luca@partner.example', invited: 'expired' })
  expect(screen.getByText(/@luca@partner.example/)).toHaveTextContent('Invitation expired')
})

it('says only that someone is invited to the others', () => {
  show({ id: 'a', name: 'Invited person', invited: 'invited' })
  expect(screen.getByText(/@Invited person/)).toHaveTextContent(/^@Invited person\s*$/)
})
