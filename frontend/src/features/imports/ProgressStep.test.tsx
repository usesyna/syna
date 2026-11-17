import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it } from 'vitest'
import type { Project } from '@/api/hooks'
import type { Import } from './api'
import { ProgressStep } from './ProgressStep'

const project = { name: 'Atlas', slug: 'atlas' } as Project

function row(progress: Import['progress']): Import {
  return { id: 'i', file_name: 'vault.zip', state: 'running', progress } as Import
}

function show(progress: Import['progress']) {
  render(
    <MemoryRouter>
      <ProgressStep row={row(progress)} workspaceSlug="ws" project={project} />
    </MemoryRouter>,
  )
}

describe('ProgressStep', () => {
  it('shows the current step with its counts and a bar that says how far it is', () => {
    show({ step: 'pages', done: 42, total: 120 })
    const current = screen.getByRole('listitem', { current: 'step' })
    expect(current).toHaveTextContent('Creating the pages')
    expect(current).toHaveTextContent('42 of 120')
    expect(screen.getByRole('progressbar', { name: 'Creating the pages' })).toHaveAttribute(
      'aria-valuenow',
      '35',
    )
  })

  it('announces the step and the nearest tenth, not every tick', () => {
    show({ step: 'pages', done: 42, total: 120 })
    expect(screen.getByRole('status')).toHaveTextContent('Creating the pages, 30%')
  })

  it('says it is waiting before the first step, and tells the person they can leave', () => {
    show({ step: 'queued', done: 0, total: 0 })
    expect(screen.getByRole('status')).toHaveTextContent('Waiting to start')
    expect(screen.getByText(/safe to leave this page/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to Atlas' })).toHaveAttribute(
      'href',
      '/w/ws/p/atlas',
    )
  })
})
