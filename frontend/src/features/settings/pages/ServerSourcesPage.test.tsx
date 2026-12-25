import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import ServerSourcesPage from './ServerSourcesPage'
import { showPage } from './testPage'

const connection = {
  id: 'c1',
  workspace_id: 'w1',
  project_id: null,
  level_rank: null,
  scope: 'instance',
  connector: 'google_drive',
  connector_name: 'Google Drive',
  name: 'Archive',
  state: 'active',
  capabilities: ['pull'],
  health: {
    consecutive_failures: 0,
    item_count: 2,
    last_success_at: new Date().toISOString(),
    next_sync_at: null,
    problem: null,
    running: false,
    sentence: '',
    sentence_code: 'ok',
    sentence_params: {},
  },
}
const conditions = { labels: [], item_types: [], authors: [], fields: { folder: ['A'] }, text: [] }
const suggestion = {
  count: 3,
  field: 'folder',
  value: 'A',
  level_rank: 10,
  project_id: 'p1',
  workspace_id: 'w1',
}
const waiting = (id: string, more: object = {}) => ({
  id,
  workspace_id: 'w1',
  connection_id: 'c1',
  title: `Plan ${id}`,
  fields: {},
  awaiting_parent: false,
  restricted: false,
  suggestion,
  ...more,
})
const project = (id: string, name: string) => ({ id, name, slug: id, role: 'owner' })

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

function show(more: object = {}) {
  return showPage(ServerSourcesPage, {
    'GET instance/connections': [connection],
    'GET me/inbox/routing/counts': {
      items: [{ workspace_id: 'w1', connection_id: 'c1', count: 3 }],
      rules: [],
    },
    'GET connections/c1/unrouted-items': [
      waiting('a'),
      waiting('b'),
      waiting('c', { restricted: true }),
    ],
    'GET connections/c1/routing-rules/suggestions': [{ conditions, suggestion, waiting: 2 }],
    'GET workspaces/w1/projects': [project('p0', 'Other'), project('p1', 'Studio')],
    ...more,
  })
}

it('puts what waits in a project, and the next ones too', async () => {
  const { sent } = show()
  await userEvent.click(await screen.findByRole('button', { name: /3 things without/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Put them in a project' }))
  const dialog = await screen.findByRole('dialog', { name: 'Where should they go?' })
  // It starts on the project where things like these already are.
  await waitFor(() => expect(within(dialog).getByRole('combobox')).toHaveValue('p1'))
  await userEvent.click(
    await within(dialog).findByRole('checkbox', { name: 'Do the same next time' }),
  )
  await userEvent.click(within(dialog).getByRole('button', { name: 'Put them there' }))
  await waitFor(() =>
    expect(sent.map(({ path }) => path)).toEqual([
      'unrouted-items/a/file',
      'unrouted-items/b/file',
      'connections/c1/routing-rules',
    ]),
  )
  expect(sent[2]?.body).toMatchObject({ conditions, project_id: 'p1' })
})

it('restores a deleted workspace', async () => {
  const { sent } = show({
    'GET instance/workspaces/trash': [
      {
        id: 'g1',
        workspace_id: 'g1',
        kind: 'workspace',
        name: 'Summer',
        icon: null,
        owners: ['Omar'],
        size_bytes: 10,
        trashed_at: new Date().toISOString(),
        purge_at: new Date(Date.now() + 2.5 * 86_400_000).toISOString(),
      },
    ],
  })
  await userEvent.click(await screen.findByRole('button', { name: /Summer, 3 more days/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Restore Summer' }))
  await waitFor(() => expect(sent[0]?.path).toBe('instance/workspaces/trash/g1/restore'))
})
