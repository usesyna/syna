import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import { AgentSteps } from './AgentSteps'
import { stepCounts } from './steps'
import type { StepView } from './steps'

const step = (tool: string, outcome: string | null = 'ok'): StepView => ({
  tool,
  label: tool,
  outcome,
})

describe('AgentSteps', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })

  it('counts the steps by kind; a refused write proposed nothing', () => {
    expect(
      stepCounts([
        step('search'),
        step('get_page'),
        step('get_row'),
        step('create_page', 'proposed'),
        step('update_page', 'ask.target_refused'),
      ]),
    ).toEqual([
      ['search', 1],
      ['read', 2],
      ['propose', 1],
    ])
  })

  it('folds the steps into one line and lists their labels when opened', () => {
    render(
      <AgentSteps
        steps={[
          step('search'),
          step('get_page'),
          step('get_page'),
          step('get_whiteboard', 'left_out'),
        ]}
      />,
    )
    const toggle = screen.getByRole('button', { name: /Searched, read 3 items/ })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('list')).not.toBeInTheDocument()
    fireEvent.click(toggle)
    const items = screen.getAllByRole('listitem').map((item) => item.textContent)
    expect(items).toEqual([
      'Searched',
      'Read a page',
      'Read a page',
      'Read a whiteboardleft out: its level cannot go to this model',
    ])
  })

  it('says what runs while a tool works', () => {
    render(<AgentSteps steps={[step('search'), step('get_page', null)]} />)
    expect(screen.getByRole('button', { name: /Reading…/ })).toBeInTheDocument()
  })

  it('shows the label of the server for a tool it does not know', () => {
    render(<AgentSteps steps={[{ tool: 'new_tool', label: 'Using new tool', outcome: 'ok' }]} />)
    fireEvent.click(screen.getByRole('button'))
    expect(screen.getByRole('listitem')).toHaveTextContent('Using new tool')
  })
})
