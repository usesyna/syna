import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { defaultLeaf, leafFits } from '../model/filters'
import type { MentionValue, Property } from '../model/types'
import { writeValueOf } from '../model/values'
import { MentionEditor } from './editors'

const ADA = '11111111-1111-4111-8111-111111111111'
const PLAN = '22222222-2222-4222-8222-222222222222'

vi.mock('@/features/search/api', async (original) => ({
  ...(await original<typeof import('@/features/search/api')>()),
  suggest: vi.fn(async ({ q }: { q: string }) =>
    'plan'.startsWith(q)
      ? [
          { page_id: PLAN, title: 'Plan', icon: null, project_name: 'Atlas', workspace_id: 'ws' },
          { page_id: null, title: 'Planning board', icon: null, workspace_id: 'ws' },
        ]
      : [],
  ),
}))

vi.mock('../api', async (original) => ({
  ...(await original<typeof import('../api')>()),
  linkablePages: vi.fn(async () => []),
}))

vi.mock('../context', () => ({
  useDatabaseContext: () => ({
    workspace: { id: 'ws' },
    database: { id: 'db' },
    members: [{ user_id: ADA, name: 'Ada', email: 'ada@example.com' }],
  }),
}))

const about: Property = {
  id: 'about',
  name: 'About',
  type: 'mention',
  config: {},
  deleted_at: null,
}

it('mentions people, days and pages, and takes them away', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const change = vi.fn()
  const day: MentionValue = { id: '2026-03-09', kind: 'date', title: '2026-03-09', icon: null }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MentionEditor prop={about} value={[day]} onChange={change} onClose={vi.fn()} />
    </QueryClientProvider>,
  )
  await user.click(screen.getByRole('option', { name: /Ada/ }))
  expect(change).toHaveBeenLastCalledWith([
    day,
    { id: `@${ADA}`, kind: 'person', title: 'Ada', icon: null },
  ])

  // A page says its project; a whiteboard is not offered.
  await user.type(screen.getByRole('combobox'), 'plan')
  await user.click(await screen.findByRole('option', { name: 'Plan Atlas' }))
  expect(change).toHaveBeenLastCalledWith([
    day,
    { id: PLAN, kind: 'doc', title: 'Plan', icon: null },
  ])
  expect(screen.queryByRole('option', { name: /Planning board/ })).toBeNull()

  await user.type(screen.getByRole('combobox'), '2026-04-01')
  await user.click(await screen.findByRole('option', { name: /Apr/ }))
  expect(change).toHaveBeenLastCalledWith([
    day,
    expect.objectContaining({ id: '2026-04-01', kind: 'date' }),
  ])

  await user.click(screen.getByRole('option', { name: /Remove/ }))
  expect(change).toHaveBeenLastCalledWith([])
})

it('writes ids and filters by them', () => {
  expect(writeValueOf(about, [{ id: `@${ADA}` }, { id: PLAN }])).toEqual([`@${ADA}`, PLAN])
  expect(defaultLeaf(about)).toEqual({ property: 'about', operator: 'contains', value: '@me' })
  for (const value of ['@me', `@${ADA}`, PLAN, '2026-03-09'])
    expect(leafFits(about, { property: 'about', operator: 'contains', value })).toBe(true)
  for (const value of ['Ada', '@', 'today'])
    expect(leafFits(about, { property: 'about', operator: 'contains', value })).toBe(false)
})
