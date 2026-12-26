import { act, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { showLinked } from './testLinked'

const hit = (more: object) => ({
  item_id: 'm1',
  title: 'Water',
  icon: null,
  item_type: 'fact',
  workspace_name: 'Community',
  project_name: 'General',
  level_rank: 0,
  page_id: null,
  whiteboard_id: null,
  snippet: [],
  ...more,
})
const SEARCH = 'GET linked-servers/s1/search'

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

it('writes in the field the words whose results it shows', async () => {
  const { router } = showLinked('search', {
    [SEARCH]: (url: URL) => ({
      hits: [hit({ title: `About ${url.searchParams.get('q')}` })],
      next_cursor: null,
    }),
  })
  const field = await screen.findByRole('searchbox')
  await userEvent.type(field, 'beans{Enter}')
  await screen.findByText('About beans')
  await userEvent.clear(field)
  await userEvent.type(field, 'leeks{Enter}')
  await screen.findByText('About leeks')
  await act(() => router.navigate(-1))
  expect(await screen.findByText('About beans')).toBeInTheDocument()
  expect(screen.getByRole('searchbox')).toHaveValue('beans')
})
