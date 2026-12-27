import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { AccessReviewLine } from '@/features/settings/pages/people/AccessReview'
import { SettingsPage } from '@/features/settings/lines/SettingsPage'
import { showPage } from '@/features/settings/pages/testPage'
import type { ReviewList } from './api'
import { ReviewPage } from './ReviewPage'

afterEach(() => vi.unstubAllGlobals())

const person = (id: string, name: string, more = {}) => ({
  id,
  user_id: `user-${id}`,
  name,
  is_external: false,
  holds: [],
  ends_on: null,
  answer: null,
  answered_by: null,
  is_there: true,
  is_yours: true,
  can_answer: true,
  can_remove: true,
  ...more,
})
const design: ReviewList = {
  id: 'l1',
  kind: 'group',
  target_id: 'g1',
  name: 'Design',
  waiting_for: ['Sara'],
  is_yours: true,
  in_trash: false,
  people: [
    person('1', 'Rosa'),
    person('2', 'Ugo', {
      holds: ['responsible'],
      is_yours: false,
      can_answer: false,
      can_remove: false,
    }),
  ],
}
const MINE = 'GET workspaces/w1/access-reviews/mine'
const ALL = 'GET workspaces/w1/access-reviews'

it('keeps at once and removes only after saying what is lost', async () => {
  const { sent } = showPage(ReviewPage, {
    [MINE]: { started_at: '2027-01-02T10:00:00Z', lists: [design] },
  })
  await userEvent.click(await screen.findByRole('button', { name: 'Keep Rosa' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({
    method: 'POST',
    path: 'workspaces/w1/access-reviews/entries/1',
    body: { answer: 'keep' },
  })
  expect(screen.queryByRole('button', { name: 'Keep Ugo' })).toBeNull()
  // The answer is in its place without reading the lists again.
  expect(await screen.findByText(/^Stays/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Keep Rosa' })).toBeNull()

  await userEvent.click(await screen.findByRole('button', { name: 'Remove Rosa' }))
  const dialog = await screen.findByRole('dialog')
  expect(dialog).toHaveTextContent('Rosa leaves the group Design now')
  expect(sent).toHaveLength(1)
  await userEvent.click(within(dialog).getByRole('button', { name: 'Remove' }))
  await waitFor(() => expect(sent[1]?.body).toEqual({ answer: 'remove' }))
})

it('says who else is awaited in a list where the owner answers for one', async () => {
  const people = [
    person('1', 'Rosa', { is_yours: false }),
    person('2', 'Sara', { holds: ['responsible'] }),
  ]
  showPage(ReviewPage, {
    [MINE]: { started_at: '2027-01-02T10:00:00Z', lists: [{ ...design, people }] },
  })
  expect(await screen.findByText('Waiting for Sara')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Keep Rosa' }))
  await waitFor(() => expect(screen.queryByText('Waiting for Sara')).toBeNull())
})

it('reads the lists again after a removal, which can change who answers for the others', async () => {
  const people = [
    person('1', 'Sara', { holds: ['responsible'] }),
    person('2', 'Rosa', { is_yours: false }),
  ]
  const review = { started_at: '2027-01-02T10:00:00Z', lists: [{ ...design, people }] }
  let now: unknown = review
  showPage(ReviewPage, { [MINE]: () => now })
  await userEvent.click(await screen.findByRole('button', { name: 'Remove Sara' }))
  now = {
    ...review,
    lists: [{ ...design, waiting_for: [], people: [person('2', 'Rosa')] }],
  }
  const dialog = await screen.findByRole('dialog')
  await userEvent.click(within(dialog).getByRole('button', { name: 'Remove' }))
  await waitFor(() => expect(screen.queryByText('Sara')).toBeNull())
  expect(screen.queryByRole('status')).toBeNull()
  expect(screen.getByRole('button', { name: 'Keep Rosa' })).toBeInTheDocument()
})

it('leaves nothing to change once the last answer ended the review', async () => {
  const review = {
    started_at: '2027-01-02T10:00:00Z',
    lists: [{ ...design, people: [person('1', 'Rosa')] }],
  }
  let now: unknown = review
  showPage(ReviewPage, { [MINE]: () => now })
  const keep = await screen.findByRole('button', { name: 'Keep Rosa' })
  now = { started_at: null, lists: [] }
  await userEvent.click(keep)
  expect(await screen.findByText(/You have answered for everybody/)).toBeInTheDocument()
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Remove Rosa' })).toBeNull())
})

it('says who is awaited, with the list closed', async () => {
  showPage(ReviewPage, {
    [MINE]: {
      started_at: '2027-01-02T10:00:00Z',
      lists: [
        {
          ...design,
          is_yours: false,
          people: design.people.map((item) => ({ ...item, is_yours: false })),
        },
      ],
    },
  })
  expect(await screen.findByText('Waiting for Sara')).toBeInTheDocument()
  expect(screen.getByText('Nobody waits for your answer.')).toBeInTheDocument()
  expect(screen.queryByText('Rosa')).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: /The group Design/ }))
  expect(screen.getByRole('button', { name: 'Keep Rosa' })).toBeInTheDocument()
})

it('an owner turns it on, starts one and downloads the last', async () => {
  const review = {
    id: 'r1',
    started_at: '2026-06-02T10:00:00Z',
    finished_at: '2026-06-20T10:00:00Z',
    with_owners: true,
    people: 9,
    answered: 7,
    removed: 2,
    gone: 1,
    trashed: 0,
  }
  const { sent } = showPage(
    () => (
      <SettingsPage page="ws.people">
        <AccessReviewLine />
      </SettingsPage>
    ),
    { [ALL]: { months: null, next_on: null, reviews: [review] } },
    '/?open=ws.accessReview',
  )
  expect(await screen.findByText('Never, unless you start one')).toBeInTheDocument()
  if (!screen.queryByRole('radio', { name: 'Every 6 months' }))
    await userEvent.click(screen.getByRole('button', { name: /Review of who has access/ }))
  expect(
    screen.getByText('7 checked, 2 removed, 1 no longer had access, 1 without an answer'),
  ).toBeInTheDocument()
  expect(screen.getByRole('link', { name: /Download the review/ })).toHaveAttribute(
    'href',
    '/api/v1/workspaces/w1/access-reviews/r1/file',
  )
  await userEvent.click(screen.getByRole('radio', { name: 'Every 6 months' }))
  await waitFor(() => expect(sent[0]).toMatchObject({ method: 'PUT', body: { months: 6 } }))
  await userEvent.click(screen.getByRole('button', { name: 'Start one now' }))
  await waitFor(() => expect(sent[1]).toMatchObject({ method: 'POST' }))
})
