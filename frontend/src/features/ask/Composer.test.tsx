import { fireEvent, render, screen } from '@testing-library/react'
import { createRef } from 'react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { agentUnavailable, learnedTools, requestMode } from './agentMode'
import type { AskRequest, AskTurn } from './api'
import { Composer } from './Composer'
import type { AgentControl } from './Composer'

function renderComposer(
  agent: Partial<AgentControl> = {},
  sourcesOnly = false,
  scopeState?: 'loading' | 'unavailable',
) {
  const control: AgentControl = {
    on: true,
    onChange: vi.fn(),
    unavailable: null,
    explain: true,
    ...agent,
  }
  const onSubmit = vi.fn()
  render(
    <MemoryRouter>
      <TooltipProvider>
        <Composer
          inputRef={createRef<HTMLTextAreaElement>()}
          value={scopeState ? 'What changed recently?' : ''}
          onChange={vi.fn()}
          onSubmit={onSubmit}
          onStop={vi.fn()}
          busy={false}
          scope={null}
          scopeState={scopeState}
          sourcesOnly={sourcesOnly}
          onSourcesOnly={vi.fn()}
          notice={null}
          onNoticeDone={vi.fn()}
          placeholder="Ask a question…"
          agent={control}
        />
      </TooltipProvider>
    </MemoryRouter>,
  )
  return { ...control, onSubmit }
}

it.each([
  ['loading', 'status', 'Loading the requested workspace or project'],
  ['unavailable', 'alert', 'The requested workspace or project is unavailable'],
] as const)('blocks form submission while the scope is %s', async (state, role, message) => {
  await i18n.changeLanguage('en')
  const { onSubmit } = renderComposer({}, false, state)
  const composer = screen.getByRole('textbox', { name: 'Your question' })
  expect(composer).toHaveValue('What changed recently?')
  expect(screen.getByRole(role)).toHaveTextContent(message)
  expect(screen.getByRole('button', { name: 'Ask' })).toBeDisabled()
  fireEvent.submit(composer.closest('form')!)
  expect(onSubmit).not.toHaveBeenCalled()
})

describe('Composer agent switch', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })

  it('is on by default and turns agent mode off', () => {
    const control = renderComposer()
    const toggle = screen.getByRole('switch', { name: 'Agent' })
    expect(toggle).toHaveAttribute('aria-checked', 'true')
    fireEvent.click(toggle)
    expect(control.onChange).toHaveBeenCalledWith(false)
  })

  it('is off and says why where agent mode cannot answer', () => {
    const control = renderComposer({ unavailable: 'scope' })
    const toggle = screen.getByRole('switch', { name: 'Agent' })
    expect(toggle).toHaveAttribute('aria-checked', 'false')
    expect(toggle).toHaveAttribute('aria-disabled', 'true')
    fireEvent.click(toggle)
    expect(control.onChange).not.toHaveBeenCalled()
    expect(screen.getByText(/Agent mode works in one workspace or project/)).toBeInTheDocument()
  })

  it('links admins to the models settings when the chat model takes no tools', () => {
    renderComposer({ unavailable: 'model', settingsHref: '/w/acme/settings/models' })
    expect(screen.getByRole('link', { name: 'Models settings' })).toHaveAttribute(
      'href',
      '/w/acme/settings/models',
    )
  })

  it('is off and says why when the instance admin turned agent mode off', () => {
    const control = renderComposer({ unavailable: 'disabled' })
    const toggle = screen.getByRole('switch', { name: 'Agent' })
    expect(toggle).toHaveAttribute('aria-checked', 'false')
    expect(toggle).toHaveAttribute('aria-disabled', 'true')
    fireEvent.click(toggle)
    expect(control.onChange).not.toHaveBeenCalled()
    expect(screen.getByText(/The instance admin turned agent mode off/)).toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })

  it('tells others that an admin can turn it on', () => {
    renderComposer({ unavailable: 'model' })
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(screen.getByText(/An admin can turn it on/)).toBeInTheDocument()
  })
})

describe('agent mode of a request', () => {
  const workspace = { kind: 'workspace' } as const

  it('leaves agent mode to the server while the switch is on, else asks for answers', () => {
    expect(requestMode(false, true, null)).toBeUndefined()
    expect(requestMode(false, false, null)).toBe('answer')
    expect(requestMode(false, true, 'model')).toBe('answer')
    expect(requestMode(true, true, null)).toBe('sources_only')
  })

  it('is unavailable for every workspace and for a model without tools', () => {
    expect(agentUnavailable({ kind: 'all' }, true)).toBe('scope')
    expect(agentUnavailable(workspace, false)).toBe('model')
    expect(agentUnavailable(workspace, undefined)).toBeNull()
    expect(agentUnavailable(workspace, true, false)).toBe('disabled')
    expect(requestMode(false, true, 'disabled')).toBe('answer')
  })

  it('learns whether the chat model accepts tools from an answer', () => {
    const asked = { question: 'q' } as AskRequest
    const turn = (change: Partial<AskTurn>) =>
      ({ mode: 'answer', outcome: 'answered', notice: null, ...change }) as AskTurn
    expect(learnedTools(workspace, asked, turn({ mode: 'agent' }))).toBe(true)
    expect(learnedTools(workspace, asked, turn({}))).toBe(false)
    expect(learnedTools(workspace, asked, turn({ notice: 'agent_unavailable' }))).toBe(false)
    expect(learnedTools(workspace, asked, turn({ notice: 'agent_disabled' }))).toBeUndefined()
    expect(learnedTools(workspace, { ...asked, mode: 'answer' }, turn({}))).toBeUndefined()
    expect(learnedTools(workspace, asked, turn({ outcome: 'no_model' }))).toBeUndefined()
    expect(learnedTools({ kind: 'all' }, asked, turn({}))).toBeUndefined()
  })
})
