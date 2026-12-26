import { act, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { linkedKeys } from './api'
import { refusal, server, showLinked } from './testLinked'

const text = (value: string) => ({
  type: 'doc',
  content: [
    {
      type: 'blockGroup',
      content: [
        {
          type: 'blockContainer',
          content: [{ type: 'paragraph', content: [{ type: 'text', text: value }] }],
        },
      ],
    },
  ],
})
const page = {
  id: 'g1',
  title: 'Gardens',
  icon: null,
  kind: 'doc',
  level_rank: 0,
  has_children: false,
  workspace_id: 'w1',
  project_id: 'p1',
  breadcrumbs: [],
  updated_at: '2026-12-01T10:00:00Z',
  content: text('Tomatoes grow here'),
  children: [],
  mentions: {},
}
const PAGE = 'GET linked-servers/s1/pages/g1'

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

async function readThen(answer: () => Response) {
  const shown = showLinked('pages/g1', { [PAGE]: page })
  await screen.findByText('Tomatoes grow here')
  shown.answers[PAGE] = answer
  await act(() => shown.client.invalidateQueries({ queryKey: [...linkedKeys.of('s1'), 'page'] }))
  return shown
}

it('says from when a page is, while its server does not answer', async () => {
  await readThen(() => refusal(502, 'linked.unreachable'))
  const notice = await screen.findByRole('alert')
  expect(notice).toHaveTextContent('Community does not answer')
  expect(notice).toHaveTextContent(/This is the page as it was at .*\d/)
  expect(screen.getByText('Tomatoes grow here')).toBeInTheDocument()
  // Nothing beside it claims to be current.
  expect(screen.queryByText(/to read\. Changed/)).not.toBeInTheDocument()
})

it.each([
  [403, 'linked.refused'],
  [404, 'linked.refused'],
  [403, 'linked.disabled'],
  [403, 'linked.host_not_allowed'],
  [502, 'linked.invalid'],
])('shows nothing of a page any more after %i %s', async (status, code) => {
  await readThen(() => refusal(status, code))
  await screen.findByRole('alert')
  expect(screen.queryByText('Tomatoes grow here')).not.toBeInTheDocument()
})

it('forgets everything of a server whose link ended', async () => {
  const shown = showLinked('pages/g1', { [PAGE]: page })
  await screen.findByText('Tomatoes grow here')
  shown.answers['GET linked-servers'] = [{ ...server, state: 'ended' }]
  shown.answers[PAGE] = () => refusal(409, 'linked.ended')
  await act(() => shown.client.invalidateQueries({ queryKey: [...linkedKeys.of('s1'), 'page'] }))
  await waitFor(() => expect(screen.queryByText('Tomatoes grow here')).not.toBeInTheDocument())
  expect(await screen.findByText('The link with Community has ended')).toBeInTheDocument()
  await waitFor(() =>
    expect(
      shown.client
        .getQueryCache()
        .findAll({ queryKey: linkedKeys.of('s1') })
        .filter((query) => query.state.data !== undefined),
    ).toEqual([]),
  )
})
