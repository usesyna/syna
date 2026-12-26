import { screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { showPage } from '@/features/settings/pages/testPage'
import type { Conversation } from '@/features/conversations/api'
import { ChannelIntegrations } from './ChannelIntegrations'

const channel = {
  id: 'c1',
  workspace_id: 'w1',
  project_id: 'p1',
  kind: 'channel',
  name: 'test',
  can_manage: false,
} as Conversation
const agent = { id: 'a1', bot_id: 'b1', user_id: 'u9', name: 'Helper', enabled: true }
const setup = { abilities: ['conversations'], read_projects: [{ id: 'p1', name: 'Atlas' }] }

it.each([
  ['it is off', { enabled: false }, setup, /it is off/],
  ['nobody may ask it', { on_mention: false }, setup, /When mentioned/],
  ['it reads no channel', {}, { ...setup, abilities: [] }, /read channels/],
  ['it is of another project', {}, { ...setup, read_projects: [] }, /the project of this channel/],
])('says why an agent in the channel does not answer: %s', async (_, change, made, words) => {
  const now = { ...agent, on_mention: true, ...change }
  showPage(() => <ChannelIntegrations conversation={channel} />, {
    'GET conversations/c1/bots': [{ id: 'b1', name: 'Helper', description: '', avatar: '' }],
    'GET workspaces/w1/bots': [],
    'GET workspaces/w1/agents': { agents: [now], can_manage: true, unavailable: null },
    'GET agents/a1': { ...now, can_manage: true, setup: made },
  })
  expect(await screen.findByText(words)).toBeVisible()
})
