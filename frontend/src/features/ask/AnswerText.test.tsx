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
    // The citation travels with the word before it.
    expect(chip.closest('.whitespace-nowrap')).toHaveTextContent(/^Tuesday1$/)
    fireEvent.focus(chip)
    expect(onActive).toHaveBeenCalledWith(1)
    fireEvent.click(chip)
    expect(onOpen).toHaveBeenCalledWith(release)
    expect(screen.getByRole('button', { name: 'Source 2' })).toBeInTheDocument()
  })
})
