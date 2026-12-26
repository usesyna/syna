import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { expect, it, vi } from 'vitest'
import type { CentreItem } from './api'
import { NotificationRow } from './NotificationRow'

vi.mock('@/features/conversations/people', () => ({
  usePeopleDirectory: () => ({ bot: () => undefined, name: () => undefined }),
}))

const item: CentreItem = {
  id: 'n',
  workspace_id: 'w',
  kind: 'invited_mentions',
  actor_id: null,
  source: { type: 'invite', id: 'i' },
  target: { type: 'invite', id: 'i' },
  thread_id: null,
  place: null,
  count: 3,
  mentions: 3,
  places: [
    { kind: 'message', title: '#launch', path: '/w/acme/c/1' },
    { kind: 'comment', title: 'Plan', path: '/w/acme/p/general/pages/2?thread=3' },
  ],
  excerpt: null,
  path: '/w/acme/c/1',
  ending: null,
  read_at: null,
  created_at: '2026-12-26T10:00:00Z',
}

function show(shown: CentreItem, onOpen = vi.fn()) {
  render(
    <MemoryRouter>
      <NotificationRow item={shown} onOpen={onOpen} />
    </MemoryRouter>,
  )
  return onOpen
}

it('says once in how many places a new member was mentioned, and opens each', () => {
  const onOpen = show(item)
  expect(
    screen.getByRole('link', { name: /You were mentioned in 3 places before you joined/ }),
  ).toHaveAttribute('href', '/w/acme/c/1')
  expect(screen.getByRole('link', { name: 'launch' })).toHaveAttribute('href', '/w/acme/c/1')
  expect(screen.getByText('and in one more place')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('link', { name: 'Comment on Plan' }))
  expect(onOpen).toHaveBeenCalledWith(item)
})

it('adds the mentions to the things assigned', () => {
  show({ ...item, kind: 'invited_assignments', count: 2, mentions: 2 })
  const row = screen.getByRole('link', { name: /You have 2 things assigned/ })
  expect(row).toHaveTextContent('You were mentioned in 2 places before you joined')
})
