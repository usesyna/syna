import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { AnswerText } from './AnswerText'
import type { AskSource } from './api'

const release = { state: 'available', number: 1, title: 'Release process' } as AskSource

describe('AnswerText', () => {
  it('names each citation after its source and opens it on click', () => {
    const onOpen = vi.fn()
    const onActive = vi.fn()
    render(
      <AnswerText
        text="Releases ship every second Tuesday [1]. Hotfixes any day [2]."
        turnKey="t1"
        sources={new Map([[1, release]])}
        active={null}
        onActive={onActive}
        onOpen={onOpen}
      />,
    )
    const chip = screen.getByRole('button', { name: 'Source 1: Release process' })
    expect(chip).toHaveAttribute('aria-controls', 't1-source-1')
    fireEvent.focus(chip)
    expect(onActive).toHaveBeenCalledWith(1)
    fireEvent.click(chip)
    expect(onOpen).toHaveBeenCalledWith(release)
    expect(screen.getByRole('button', { name: 'Source 2' })).toBeInTheDocument()
  })

  it('keeps a chip in place when the highlighted citation changes, so a click still lands', () => {
    const props = {
      text: 'Releases ship every second Tuesday [1].',
      turnKey: 't1',
      onActive: vi.fn(),
      onOpen: vi.fn(),
    }
    const { rerender } = render(
      <AnswerText {...props} sources={new Map([[1, release]])} active={null} />,
    )
    const chip = screen.getByRole('button', { name: 'Source 1: Release process' })
    rerender(<AnswerText {...props} sources={new Map([[1, release]])} active={1} />)
    expect(screen.getByRole('button', { name: 'Source 1: Release process' })).toBe(chip)
    expect(chip).toHaveAttribute('data-active', 'true')
  })

  const view = (text: string, writing = false) =>
    render(
      <AnswerText
        text={text}
        turnKey="t1"
        sources={new Map([[1, release]])}
        active={null}
        onActive={vi.fn()}
        onOpen={vi.fn()}
        writing={writing}
      />,
    )

  it('renders Markdown with citations inside lists and tables', () => {
    view(
      '## Plan\n\n**Ship** on `Tuesday` [1]\n\n- one [1]\n- two\n\n| a | b |\n|---|---|\n| x | y [1] |',
    )
    expect(screen.getByRole('heading', { name: 'Plan' })).toBeInTheDocument()
    expect(screen.getByText('Ship').tagName).toBe('STRONG')
    expect(screen.getByText('Tuesday').tagName).toBe('CODE')
    expect(screen.getAllByRole('listitem')).toHaveLength(2)
    const chips = screen.getAllByRole('button', { name: 'Source 1: Release process' })
    expect(chips).toHaveLength(3)
    expect(screen.getByRole('cell', { name: /y/ })).toContainElement(chips[2]!)
  })

  it('never renders HTML, images or links', () => {
    const { container } = view(
      'See [the docs](https://evil.example) ![pic](https://evil.example/p.png) <b>raw</b> <script>x</script>',
    )
    expect(container.querySelector('a, img, b, script')).toBeNull()
    expect(container).toHaveTextContent('See the docs')
  })

  it('waits for the rest of a table while it is written', () => {
    const { container } = view('Intro\n\n| a | b |', true)
    expect(container).toHaveTextContent('Intro')
    expect(container).not.toHaveTextContent('|')
  })
})
