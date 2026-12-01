import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import type { Action, Conditions, Trigger } from './api'
import { EMPTY_CONDITIONS, defaultAction } from './draft'
import { RuleEditorPage } from './RuleEditorPage'
import type { SentenceContext } from './sentence'

const { useRule } = vi.hoisted(() => ({ useRule: vi.fn() }))

vi.mock('./api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api')>()),
  useRule,
  useMatches: () => ({ data: { items: [] } }),
}))
vi.mock('@/api/hooks', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/hooks')>()),
  useMe: () => ({ data: { user: { id: 'owner' } } }),
  useProjects: () => ({ data: [{ id: 'project', name: 'Homelab' }] }),
}))
vi.mock('@/features/people/api', () => ({ useMembers: () => ({ data: [] }) }))
vi.mock('@/features/shell/WorkspaceContext', () => ({
  useCurrentWorkspace: () => ({
    id: 'workspace',
    slug: 'home',
    kind: 'personal',
    role: 'owner',
    time_zone: 'UTC',
  }),
  usePageTitle: () => undefined,
  TopBarSlot: () => null,
}))
vi.mock('./useSentence', () => ({
  useSentenceContext: (): SentenceContext => ({
    t: i18n.getFixedT('en', 'automations'),
    language: 'en',
    projectName: (id) => (id === 'project' ? 'Homelab' : undefined),
    channelName: (id) => (id === 'channel' ? 'updates' : undefined),
    pageTitle: () => undefined,
    connectionName: () => undefined,
    personName: () => undefined,
    levelName: String,
    sourceName: String,
  }),
}))

function editRule(trigger: Trigger, action: Action, conditions: Partial<Conditions> = {}) {
  useRule.mockReturnValue({
    data: {
      id: 'rule',
      name: 'Test rule',
      trigger,
      action,
      conditions: { ...EMPTY_CONDITIONS, ...conditions },
      can_edit: true,
      project_id: 'project',
      owner_id: 'owner',
      enabled: false,
    },
  })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={['/rule/edit']}>
        <Routes>
          <Route path="/:ruleId/edit" element={<RuleEditorPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

it('warns next to the dry run for a frequent model rule and updates as the schedule changes', async () => {
  const user = userEvent.setup()
  editRule(
    { type: 'schedule', every: 'interval', interval_minutes: 15, time: null, weekday: null },
    defaultAction('summarise'),
  )

  const dryRun = screen.getByRole('region', { name: 'Try it' })
  const warning = screen.getByRole('alert')
  const enable = screen.getByRole('switch', { name: 'On after saving' })
  expect(dryRun.compareDocumentPosition(warning) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(within(warning).getByText('Every 15 minutes, up to 96 times a day.')).toBeVisible()
  expect(within(warning).getByText('Each run can call the model.')).toBeVisible()
  expect(enable).toHaveAccessibleDescription(/up to 96 times a day/)

  await user.click(screen.getByRole('button', { name: 'When: Every 15 minutes. Change' }))
  await user.selectOptions(screen.getByRole('combobox', { name: 'Every…' }), '60')

  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.getByText('Every hour, up to 24 times a day.')).toBeVisible()
  expect(enable).toHaveAccessibleDescription('Every hour, up to 24 times a day.')
})

it('warns about posting to a channel for every matching imported item', () => {
  editRule(
    { type: 'memory_item', events: ['created'], debounce_seconds: 30 },
    { type: 'notify', user_ids: [], conversation_id: 'channel' },
    { kinds: ['source'], exclude_source_types: ['manual'] },
  )

  const warning = screen.getByRole('alert')
  expect(within(warning).getByText('For every item imported into Homelab.')).toBeVisible()
  expect(within(warning).getByText('Each run can post to #updates.')).toBeVisible()
})

it('keeps an existing page as the digest destination while its page is picked', async () => {
  const user = userEvent.setup()
  editRule({ type: 'manual' }, defaultAction('digest'))
  await user.click(screen.getByRole('button', { name: /^Then: .* Change$/ }))
  const approval = screen.getByRole('switch', { name: 'Wait for approval before publishing' })
  expect(approval).toBeDisabled()

  await user.click(screen.getByRole('radio', { name: /A page that exists/ }))

  expect(screen.getByRole('radio', { name: /A page that exists/ })).toBeChecked()
  expect(screen.getByRole('searchbox', { name: 'Find a page by title' })).toBeVisible()
  expect(approval).toBeEnabled()
})
