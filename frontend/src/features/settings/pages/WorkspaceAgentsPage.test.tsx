import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { priceHint } from '@/features/workspaceAgents/setup'
import { showPage, workspace } from './testPage'
import WorkspaceAgentsPage from './WorkspaceAgentsPage'

const agent = {
  id: 'a1',
  bot_id: 'b1',
  user_id: 'u9',
  name: 'Reporter',
  description: 'Writes the summary',
  avatar: '🗞️',
  enabled: true,
  pause_reason: null,
  on_mention: false,
  last_run_at: null,
  unavailable: null,
}
const models = [
  { model: 'chat', name: 'big-1', unavailable: null, input_usd: '4', output_usd: '20' },
  { model: 'fast', name: 'small-1', unavailable: null, input_usd: '0.10', output_usd: '0.50' },
]
const setup = {
  instructions: 'Write what changed',
  template: null,
  sponsor: { id: 'u1', name: 'Maya' },
  read_projects: [
    { id: 'p1', name: 'Atlas' },
    { id: 'p2', name: 'Launch' },
  ],
  write_project_ids: ['p2'],
  hidden_projects: 0,
  max_level_rank: 0,
  abilities: ['pages', 'databases', 'write_pages'],
  schedule: {
    every: 'weekly',
    time: '17:00',
    weekday: 'friday',
    day: null,
    time_zone: 'Europe/Rome',
  },
  event: null,
  model: 'chat',
  models,
  monthly_budget_usd: '5.00',
  spent_this_month_usd: '1.20',
  max_actions: 2,
  next_run_at: null,
}
const detail = { ...agent, can_manage: true, setup }
const run = {
  id: 'r1',
  agent_id: 'a1',
  status: 'succeeded',
  trigger: 'schedule',
  reason: null,
  restricted: false,
  restricted_because: null,
  model: 'fake',
  created_at: '2026-12-25T17:00:00Z',
  started_at: '2026-12-25T17:00:00Z',
  finished_at: '2026-12-25T17:01:00Z',
  actions: 1,
  cost_usd: '0.04',
  unverified: 1,
}
const change = {
  index: 0,
  tool: 'update_page',
  proposed: false,
  target: { kind: 'page', id: 'g1', title: 'Week 52', page_id: 'g1', conversation_id: null },
  count: 1,
  can_undo: true,
  undone_at: null,
}
const runDetail = {
  ...run,
  asked_by: null,
  started_from: null,
  answer: 'The launch moved [1]. <img src=x>',
  sources: [{ number: 1, kind: 'page', id: 'g2', title: 'Plan', page_id: 'g2' }],
  read: [{ kind: 'page', id: 'g2', title: 'Plan', page_id: 'g2', conversation_id: null }],
  read_total: 3,
  steps: [],
  changes: [change],
  verification: { done: true, follows_instructions: true, unverified: ['The price doubled'] },
  conversation_id: null,
}
const template = {
  key: 'late_tasks',
  name: 'Late tasks',
  description: '',
  avatar: '⏰',
  instructions: 'Find the late tasks',
  abilities: ['pages'],
  schedule: { every: 'daily', time: '08:30', weekday: null, day: null, time_zone: 'UTC' },
  monthly_budget_usd: '5',
  max_actions: 1,
}
const projects = [
  { id: 'p1', slug: 'atlas', name: 'Atlas', role: 'admin', default_level_rank: 10 },
  { id: 'p2', slug: 'launch', name: 'Launch', role: 'admin', default_level_rank: 20 },
]
const levels = [
  { id: 'l1', rank: 0, name: 'Public', color: '' },
  { id: 'l2', rank: 10, name: 'Internal', color: '' },
]
const LIST = '/settings/w/acme/agents'

function show(path: string, answers: Record<string, unknown> = {}) {
  return showPage(
    WorkspaceAgentsPage,
    {
      'GET workspaces/w1/agents': { agents: [agent], can_manage: true, unavailable: null },
      'GET workspaces/w1/agent-templates': [template],
      'GET workspaces/w1/projects': projects,
      'GET workspaces/w1/levels': levels,
      'POST workspaces/w1/agents': detail,
      'GET agents/a1': detail,
      'PUT agents/a1': detail,
      'PUT agents/a1/enabled': { ...detail, enabled: false },
      'GET agents/a1/runs': { runs: [run], has_more: false },
      'GET agent-runs/r1': runDetail,
      'POST agent-runs/r1/changes/0/undo': {
        ...runDetail,
        changes: [{ ...change, can_undo: false, undone_at: '2026-12-25T18:00:00Z' }],
      },
      ...answers,
    },
    path,
  )
}

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

describe('the agents of a workspace', () => {
  it('starts one from an example, off, writing nowhere, at the usual level of its project', async () => {
    const { sent, router } = show(LIST)
    await userEvent.click(await screen.findByRole('button', { name: 'Use Late tasks' }))
    const dialog = await screen.findByRole('dialog', { name: 'New agent' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create' }))
    expect(within(dialog).getByText('Choose at least one project.')).toBeVisible()
    expect(sent).toEqual([])
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Atlas' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0]?.body).toMatchObject({
      template: 'late_tasks',
      language: 'en',
      read_project_ids: ['p1'],
      write_project_ids: [],
      max_level_rank: 10,
    })
    await waitFor(() => expect(router.state.location.pathname).toBe(`${LIST}/a1`))
  })

  it('asks for the examples, and creates, in the language of the interface', async () => {
    await i18n.changeLanguage('it')
    const { sent } = show(LIST)
    await userEvent.click(await screen.findByRole('button', { name: 'Usa Attività in ritardo' }))
    const asked = vi.mocked(fetch).mock.calls.map(([request]) => (request as Request).url)
    expect(asked.find((url) => url.includes('agent-templates'))).toContain('language=it')
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Atlas' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Crea' }))
    await waitFor(() => expect(sent[0]?.body).toMatchObject({ language: 'it' }))
  })

  it('tells who is not an admin what their agents spent, and offers where they write', async () => {
    Object.assign(workspace, { role: 'editor' })
    try {
      show(LIST, {
        'GET workspaces/w1/agents': {
          agents: [agent],
          can_manage: true,
          unavailable: null,
          yours: { monthly_budget_usd: '5', spent_this_month_usd: '1.2' },
        },
        'GET workspaces/w1/projects': [projects[0], { ...projects[1], role: 'viewer' }],
      })
      expect(await screen.findByText(/spent \$1\.20 of the \$5\.00/)).toBeVisible()
      expect(screen.queryByText(/Monthly limit for each/)).toBeNull()
      await userEvent.click(screen.getByRole('button', { name: 'New agent' }))
      const dialog = await screen.findByRole('dialog')
      expect(within(dialog).queryByRole('checkbox', { name: 'Launch' })).toBeNull()
      expect(within(dialog).getByRole('checkbox', { name: 'Atlas' })).toBeVisible()
    } finally {
      Object.assign(workspace, { role: 'owner' })
    }
  })

  it('lets an admin change the limit of each person', async () => {
    const { sent } = show(LIST, {
      'GET workspaces/w1/settings': { agents_monthly_usd: 5 },
      'PATCH workspaces/w1/settings': { agents_monthly_usd: 12 },
    })
    await userEvent.click(await screen.findByRole('button', { name: /^Monthly limit for each/ }))
    const field = await screen.findByRole('textbox')
    await userEvent.clear(field)
    await userEvent.type(field, '12{Enter}')
    await waitFor(() => expect(sent[0]?.body).toEqual({ agents_monthly_usd: 12 }))
  })

  it('says why there is nothing to create without a model', async () => {
    show(LIST, {
      'GET workspaces/w1/agents': { agents: [], can_manage: true, unavailable: 'no_model' },
    })
    expect(await screen.findByText(/this server has none/)).toBeVisible()
    expect(screen.queryByRole('button', { name: 'New agent' })).toBeNull()
    expect(screen.queryByText('Ready examples')).toBeNull()
  })

  it('shows who only reads what an agent did, and nothing to change', async () => {
    show(`${LIST}/a1`, { 'GET agents/a1': { ...agent, can_manage: false, setup: null } })
    expect(await screen.findByText('What it did')).toBeVisible()
    expect(screen.queryByRole('switch')).toBeNull()
    expect(screen.queryByText('Monthly budget')).toBeNull()
  })
})

describe('one agent', () => {
  it('saves one thing and keeps the rest; it stops writing where it stops reading', async () => {
    const { sent } = show(`${LIST}/a1`)
    await userEvent.click(await screen.findByRole('button', { name: /^Reads/ }))
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Launch' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0]?.body).toMatchObject({
      name: 'Reporter',
      instructions: 'Write what changed',
      read_project_ids: ['p1'],
      write_project_ids: [],
      schedule: { every: 'weekly', time: '17:00' },
    })
  })

  it('says when nothing starts it, and lets people ask it in one step', async () => {
    const setup = { ...detail.setup, abilities: ['pages'], schedule: null, event: null }
    const idle = { ...detail, enabled: true, on_mention: false, setup }
    const { sent } = show(`${LIST}/a1`, { 'GET agents/a1': idle })
    await userEvent.click(await screen.findByRole('button', { name: 'Let people ask it with @' }))
    await waitFor(() =>
      expect(sent[0]?.body).toMatchObject({
        on_mention: true,
        abilities: ['pages', 'conversations'],
      }),
    )
  })

  it('chooses the smaller model, told by name and by how much less it costs', async () => {
    const { sent } = show(`${LIST}/a1`)
    await userEvent.click(await screen.findByRole('button', { name: /The usual one.*big-1/ }))
    expect(screen.getByText(/at least 40 times less/)).toBeVisible()
    await userEvent.click(screen.getByRole('radio', { name: /The smaller one, small-1/ }))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0]?.body).toMatchObject({ model: 'fast', monthly_budget_usd: '5.00' })
  })

  it('says that its model is gone, and does not offer to start it', async () => {
    const gone = { ...models[1], name: null, unavailable: 'no_model', input_usd: null }
    show(`${LIST}/a1`, {
      'GET agents/a1': {
        ...detail,
        unavailable: 'no_model',
        setup: { ...setup, model: 'fast', models: [models[0], gone] },
      },
    })
    expect(await screen.findByText(/the model chosen for it is not set up/)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Start now' })).toBeDisabled()
    // What it is on can still be turned off.
    expect(screen.getByRole('switch', { name: 'On' })).toBeEnabled()
  })

  it.each([
    [['4', '20'], ['0.10', '0.50'], { is: 'lower', times: 40 }],
    [['5', '25'], ['2', '5'], { is: 'lower', times: 2 }],
    [['3', '15'], ['2', '10'], { is: 'little' }],
    [['1', '5'], ['1', '5'], { is: 'same' }],
    [['1', '5'], ['2', '10'], { is: 'higher' }],
    [['2', '5'], ['1', '10'], null],
    [['2', '5'], [null, null], null],
  ])('compares prices only when they agree: %j and %j', (usual, fast, told) => {
    const priced = ([input_usd, output_usd]: (string | null)[], model: 'chat' | 'fast') => ({
      model,
      name: model,
      unavailable: null,
      input_usd: input_usd ?? null,
      output_usd: output_usd ?? null,
    })
    expect(priceHint(priced(usual, 'chat'), priced(fast, 'fast'))).toEqual(told)
  })

  it('turns off at once', async () => {
    const { sent } = show(`${LIST}/a1`)
    await userEvent.click(await screen.findByRole('switch', { name: 'On' }))
    await waitFor(() => expect(sent[0]?.body).toEqual({ enabled: false }))
  })

  it('tells a run with its sources, what it could not verify and the undo', async () => {
    const { sent } = show(`${LIST}/a1`)
    await userEvent.click(
      await screen.findByRole('button', { name: /1 change, \$0\.04, with fake/ }),
    )
    expect(await screen.findByRole('link', { name: '[1]' })).toHaveAttribute('href', '/pages/g2')
    expect(document.querySelector('img[src="x"]')).toBeNull()
    expect(screen.getByText('The price doubled')).toBeVisible()
    expect(screen.getByText('And 2 more.')).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(await screen.findByText(/^Changed the page\. Undone/)).toBeVisible()
    expect(sent[0]?.path).toBe('agent-runs/r1/changes/0/undo')
  })

  it.each([
    [{ done: false, follows_instructions: null, unverified: [] }, 'This run was not checked.'],
    [{ done: true, follows_instructions: null, unverified: [] }, 'This run was not checked.'],
    [
      { done: true, follows_instructions: false, unverified: [] },
      /^It may not have followed its instructions/,
    ],
  ])('never tells a verdict nobody gave', async (verification, told) => {
    show(`${LIST}/a1`, { 'GET agent-runs/r1': { ...runDetail, verification } })
    await userEvent.click(await screen.findByRole('button', { name: /1 change, \$0\.04/ }))
    expect(await screen.findByText(told)).toBeVisible()
    expect(screen.queryByText(/It followed its instructions/)).toBeNull()
  })

  it('says of a run on closed content only that it happened', async () => {
    show(`${LIST}/a1`, {
      'GET agents/a1/runs': {
        runs: [{ ...run, restricted: true, unverified: 0 }],
        has_more: false,
      },
    })
    expect(await screen.findByText(/It read something you cannot open/)).toBeVisible()
    expect(screen.queryByRole('button', { name: /1 change/ })).toBeNull()
  })

  it('does not call closed what no longer exists', async () => {
    show(`${LIST}/a1`, {
      'GET agents/a1/runs': {
        runs: [{ ...run, restricted: true, restricted_because: 'gone', unverified: 0 }],
        has_more: false,
      },
    })
    expect(await screen.findByText(/Something it read no longer exists/)).toBeVisible()
    expect(screen.queryByText(/you cannot open/)).toBeNull()
  })
})
