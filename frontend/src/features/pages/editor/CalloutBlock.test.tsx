import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterAll, describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import { CalloutView } from './CalloutBlock'

afterAll(() => i18n.changeLanguage('en'))

function draw(props: Parameters<typeof CalloutView>[0]['props']) {
  return render(
    <CalloutView props={props} editable={false} onChange={() => {}} contentRef={() => {}} />,
  )
}

describe('CalloutView', () => {
  it('names the tone on the trigger even when it is read only and restyled', async () => {
    await i18n.changeLanguage('en')
    draw({ tone: 'warning', icon: 'star', color: 'blue' })
    const trigger = screen.getByRole('button', { name: 'Callout style: Warning' })
    expect(trigger).toBeDisabled()
    expect(trigger).toHaveAttribute('title', 'Callout style: Warning')
  })

  it('names the tone in italian', async () => {
    await i18n.changeLanguage('it')
    draw({ tone: 'decision' })
    expect(screen.getByRole('button', { name: 'Stile del riquadro: Decisione' })).toBeDisabled()
  })

  it('marks the chosen type, icon and colour in the secondary colour, and rings each swatch in its hue', async () => {
    await i18n.changeLanguage('en')
    const user = userEvent.setup()
    render(
      <CalloutView
        props={{ tone: 'note', icon: 'idea', color: 'blue' }}
        editable
        onChange={() => {}}
        contentRef={() => {}}
      />,
    )
    await user.click(screen.getByRole('button', { name: 'Callout style: Note' }))
    for (const pressed of screen.getAllByRole('button', { pressed: true })) {
      expect(pressed).toHaveClass('bg-secondary-soft', 'text-secondary-text')
    }
    expect(screen.getAllByRole('button', { pressed: true })).toHaveLength(3)
    expect(screen.getByRole('button', { name: 'Decision' })).not.toHaveClass('bg-secondary-soft')
    const swatch = screen.getByRole('button', { name: 'Blue' }).querySelector('span')!
    expect(swatch.style.borderColor).toBe('var(--color-info-text)')
  })
})
