import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { usedFor } from './ai/usedFor'
import AiPage from './AiPage'
import { showPage, workspace } from './testPage'

const levels = [
  { id: 'l0', rank: 0, name: 'Everyone', key: null, color: 'gray' },
  { id: 'l1', rank: 10, name: 'Team', key: null, color: 'blue' },
  { id: 'l2', rank: 30, name: 'Board', key: null, color: 'red' },
]
const totals = {
  calls: 2,
  input_tokens: 10,
  output_tokens: 4,
  cost_usd: 1.5,
  unpriced_calls: 0,
}
const models = [
  {
    slot: 'chat',
    configured: true,
    has_workspace_key: true,
    model: 'qwen3',
    provider: 'openai_compatible',
    base_url: 'https://models.example.com/v1',
    source: 'workspace',
    tools: true,
  },
]
const answers = (limit: number | null) => ({
  'GET workspaces/w1/settings': {
    external_processing_max_rank: limit,
    index_direct_messages: true,
  },
  'PATCH workspaces/w1/settings': (body: unknown) => ({
    external_processing_max_rank: limit,
    index_direct_messages: true,
    ...(body as object),
  }),
  'GET workspaces/w1/rules': {
    external_processing_max_rank: limit,
    index_direct_messages: false,
    models: [{ slot: 'chat', model: 'qwen3', source: 'instance', configured: true }],
  },
  'GET workspaces/w1/levels': levels,
  'GET workspaces/w1/search/status': {
    semantic: 'available',
    embedded: 5,
    pending: 0,
    failed: 0,
    above_ceiling: 3,
    last_error: null,
  },
  'GET workspaces/w1/usage': {
    since: '2026-12-01',
    total: totals,
    by_day: [],
    by_feature: [{ feature: 'ask.answer', ...totals }],
    by_member: [
      { user_id: null, name: null, ...totals },
      { user_id: 'gone', name: null, ...totals },
    ],
  },
  'GET workspaces/w1/models': models,
  'PUT workspaces/w1/models/chat': models,
})

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => {
  workspace.role = 'owner'
  vi.unstubAllGlobals()
})

it('asks before the AI reads more, and not before it reads less', async () => {
  const user = userEvent.setup()
  const { sent } = showPage(AiPage, answers(10))
  const line = await screen.findByRole('button', { name: /What AI can read/ })
  await waitFor(() => expect(line).toHaveTextContent('Up to Team, 3 items stay out'))
  await user.click(line)
  await user.click(screen.getByRole('radio', { name: /^Everything/ }))
  const question = await screen.findByRole('dialog')
  expect(question).toHaveTextContent('3 more items')
  expect(sent).toEqual([])
  await user.click(within(question).getByRole('button', { name: 'Yes, let it read them' }))
  // Who does not see beyond the levels sets the highest one, not "no limit".
  await waitFor(() => expect(sent[0]?.body).toEqual({ external_processing_max_rank: 30 }))
})

it('lowers the limit at once', async () => {
  const user = userEvent.setup()
  const { sent } = showPage(AiPage, answers(10))
  await user.click(await screen.findByRole('button', { name: /What AI can read/ }))
  await user.click(await screen.findByRole('radio', { name: /^Only what is Everyone/ }))
  await waitFor(() => expect(sent[0]?.body).toEqual({ external_processing_max_rank: 0 }))
})

it('opens on what it costs and tells who is no longer here from automatic jobs', async () => {
  const user = userEvent.setup()
  showPage(AiPage, answers(null))
  expect(await screen.findByRole('button', { name: /What it costs/ })).toHaveAttribute(
    'aria-expanded',
    'true',
  )
  await user.click(await screen.findByRole('radio', { name: 'By person' }))
  expect(await screen.findByText('Automatic jobs')).toBeVisible()
  expect(screen.getByText('A deleted account')).toBeVisible()
})

it('sends back that the model accepts tools when another field is changed', async () => {
  const user = userEvent.setup()
  const { sent } = showPage(AiPage, answers(null))
  await user.click(await screen.findByRole('button', { name: /^Advanced/ }))
  await user.click(await screen.findByRole('button', { name: /^Model for answers/ }))
  await user.click(await screen.findByRole('button', { name: 'Edit' }))
  const dialog = await screen.findByRole('dialog')
  const name = within(dialog).getByDisplayValue('qwen3')
  await user.clear(name)
  await user.type(name, 'qwen4')
  await user.click(within(dialog).getByRole('button', { name: 'Save' }))
  await waitFor(() =>
    expect(sent[0]).toMatchObject({ method: 'PUT', body: { model: 'qwen4', tools: true } }),
  )
})

it('sends a plain http address: only the server knows the hosts it allows', async () => {
  const user = userEvent.setup()
  const { sent } = showPage(AiPage, answers(null))
  await user.click(await screen.findByRole('button', { name: /^Advanced/ }))
  await user.click(await screen.findByRole('button', { name: /^Model for answers/ }))
  await user.click(await screen.findByRole('button', { name: 'Edit' }))
  const dialog = await screen.findByRole('dialog')
  const address = within(dialog).getByDisplayValue('https://models.example.com/v1')
  await user.clear(address)
  await user.type(address, 'http://ollama:11434/v1')
  await user.click(within(dialog).getByRole('button', { name: 'Save' }))
  await waitFor(() =>
    expect(sent[0]).toMatchObject({ method: 'PUT', body: { base_url: 'http://ollama:11434/v1' } }),
  )
})

it('shows the rules to a member without asking for what only managers read', async () => {
  workspace.role = 'editor'
  showPage(AiPage, answers(10))
  expect(await screen.findByText('Up to Team')).toBeVisible()
  expect(screen.queryByRole('switch')).toBeNull()
  const asked = vi.mocked(fetch).mock.calls.map(([request]) => (request as Request).url)
  expect(asked.some((url) => /settings$|usage|\/models|status/.test(url))).toBe(false)
})

it('puts each feature in a family people know', () => {
  expect(usedFor('chat.answer')).toBe('answers')
  expect(usedFor('automation.fill_property')).toBe('fields')
  expect(usedFor('automation.summary')).toBe('jobs')
  expect(usedFor('new.thing')).toBe('other')
})
