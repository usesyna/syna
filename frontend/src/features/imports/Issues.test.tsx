import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { Issues } from './Issues'
import { progressFraction } from './ProgressStep'
import { Stepper } from './Stepper'

describe('Issues', () => {
  it('shows a count first and each reason once opened', async () => {
    render(
      <Issues
        tone="skip"
        title="1 item won't be imported"
        explanation="These are left out."
        issues={[{ path: '.obsidian', reason: 'Obsidian settings are not imported' }]}
      />,
    )
    const summary = screen.getByText("1 item won't be imported")
    await userEvent.click(summary)
    expect(screen.getByText('.obsidian')).toBeVisible()
    expect(screen.getByText('Obsidian settings are not imported')).toBeVisible()
  })

  it('says how many more there are past the first hundred', () => {
    const issues = Array.from({ length: 103 }, (_, index) => ({ path: `p${index}`, reason: 'x' }))
    render(<Issues tone="loss" title="103 items" explanation="e" issues={issues} />)
    expect(screen.getAllByRole('listitem')).toHaveLength(100)
    expect(screen.getByText('And 3 more.')).toBeInTheDocument()
  })

  it('renders nothing for no issues', () => {
    const { container } = render(<Issues tone="skip" title="t" explanation="e" issues={[]} />)
    expect(container).toBeEmptyDOMElement()
  })
})

describe('progressFraction', () => {
  it('is unknown until the step has a total, and never passes one', () => {
    expect(progressFraction(null)).toBeNull()
    expect(progressFraction({ step: 'reading', done: 0, total: 0 })).toBeNull()
    expect(progressFraction({ step: 'pages', done: 30, total: 120 })).toBe(0.25)
    expect(progressFraction({ step: 'pages', done: 130, total: 120 })).toBe(1)
  })
})

describe('Stepper', () => {
  it('marks the current step and says which are completed', () => {
    render(<Stepper current="review" />)
    expect(screen.getByRole('list', { name: 'Steps of the import' })).toBeInTheDocument()
    const items = screen.getAllByRole('listitem')
    expect(items[1]).toHaveAttribute('aria-current', 'step')
    expect(items[0]).toHaveTextContent('(completed)')
    expect(items[2]).not.toHaveAttribute('aria-current')
  })
})
