import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import type { Rule } from './api'
import { AgentLimitsNote } from './parts'

const { mutate, useRuleCommand } = vi.hoisted(() => {
  const mutate = vi.fn()
  return {
    mutate,
    useRuleCommand: vi.fn(() => ({ mutate, reset: vi.fn(), isPending: false, error: null })),
  }
})

vi.mock('./api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api')>()),
  useRuleCommand,
}))

beforeEach(async () => {
  mutate.mockReset()
  await i18n.changeLanguage('en')
})

function rule(fields: Partial<Rule> = {}): Rule {
  return {
    id: 'rule',
    owner_id: 'owner',
    pause_code: null,
    agent_limits: {
      token_name: 'Planner',
      project_ids: null,
      max_level_rank: null,
      include_conversations: false,
    },
    ...fields,
  } as Rule
}

it('says nothing about a rule a person wrote', () => {
  const { container } = render(<AgentLimitsNote rule={rule({ agent_limits: null })} isOwner />)
  expect(container).toBeEmptyDOMElement()
})

it('names the token whose limits the rule works within, and only the owner removes them', () => {
  const { rerender } = render(<AgentLimitsNote rule={rule()} isOwner={false} />)
  expect(screen.getByRole('note')).toHaveTextContent(
    'Written or changed by an agent: it works only within the limits of the token “Planner”.',
  )
  expect(screen.queryByRole('button')).toBeNull()

  rerender(<AgentLimitsNote rule={rule({ pause_code: 'agent_token_revoked' })} isOwner />)
  expect(screen.getByRole('note')).toHaveTextContent(
    'That token was revoked together with its rules',
  )
  expect(screen.getByRole('button', { name: "Remove the agent's limits" })).toBeVisible()
})

it('asks before removing the limits, then removes them', async () => {
  const user = userEvent.setup()
  render(<AgentLimitsNote rule={rule()} isOwner />)
  expect(useRuleCommand).toHaveBeenCalledWith('remove-agent-limits')

  await user.click(screen.getByRole('button', { name: "Remove the agent's limits" }))
  const dialog = screen.getByRole('dialog', { name: "Remove the agent's limits?" })
  expect(dialog).toHaveTextContent('run with your full access')
  expect(mutate).not.toHaveBeenCalled()

  await user.click(screen.getByRole('button', { name: 'Remove the limits' }))
  expect(mutate).toHaveBeenCalledWith('rule', expect.anything())
})

it('speaks Italian', async () => {
  await i18n.changeLanguage('it')
  render(<AgentLimitsNote rule={rule()} isOwner />)
  expect(screen.getByRole('note')).toHaveTextContent(
    'Scritta o modificata da un agente: lavora solo entro i limiti del token «Planner».',
  )
  expect(screen.getByRole('button', { name: "Togli i limiti dell'agente" })).toBeVisible()
})
