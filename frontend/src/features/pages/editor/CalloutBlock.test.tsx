import { render, screen } from '@testing-library/react'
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
    const trigger = screen.getByRole('button', { name: 'Callout style: warning' })
    expect(trigger).toBeDisabled()
    expect(trigger).toHaveAttribute('title', 'Callout style: warning')
  })

  it('names the tone in italian', async () => {
    await i18n.changeLanguage('it')
    draw({ tone: 'decision' })
    expect(screen.getByRole('button', { name: 'Stile del riquadro: decisione' })).toBeDisabled()
  })
})
