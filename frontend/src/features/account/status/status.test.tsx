import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { menuState } from './menuState'
import { PersonName } from './PersonStatus'

const NOW = new Date('2026-11-17T14:20:00Z')
const LATER = '2026-11-17T16:00:00Z'
const EARLIER = '2026-11-17T12:00:00Z'

describe('menu state', () => {
  it('shows active, without a status or a pause, before anything is known', () => {
    expect(menuState(undefined, NOW)).toEqual({
      presence: 'active',
      status: null,
      pausedUntil: null,
    })
  })

  it('shows away by hand, the status and the running pause', () => {
    const status = { text: 'In a meeting', emoji: '📅', expires_at: LATER }
    expect(menuState({ status, away: true, notifications_paused_until: LATER }, NOW)).toEqual({
      presence: 'away',
      status,
      pausedUntil: new Date(LATER),
    })
  })

  it('drops a status and a pause that have ended', () => {
    const state = menuState(
      {
        status: { text: 'Lunch', emoji: '🍜', expires_at: EARLIER },
        away: false,
        notifications_paused_until: EARLIER,
      },
      NOW,
    )
    expect(state.status).toBeNull()
    expect(state.pausedUntil).toBeNull()
  })
})

describe('name with status', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })

  function renderName(status: Parameters<typeof PersonName>[0]['status']) {
    return render(
      <TooltipProvider>
        <PersonName name="Giulia Ferri" status={status} />
      </TooltipProvider>,
    )
  }

  it('puts the emoji after the name and says the words and the end', () => {
    const end = new Date(Date.now() + 3 * 3600_000)
    end.setSeconds(0, 0)
    renderName({ text: 'In a meeting', emoji: '📅', expires_at: end.toISOString() })
    const emoji = screen.getByRole('img')
    expect(emoji).toHaveTextContent('📅')
    expect(emoji.getAttribute('aria-label')).toMatch(/^In a meeting · until /)
    expect(screen.getByText('Giulia Ferri').nextElementSibling).toBe(emoji)
  })

  it('shows a speech balloon for words without an emoji, and nothing without a status', () => {
    const { unmount } = renderName({ text: 'Back at 3', emoji: '', expires_at: null })
    expect(screen.getByRole('img', { name: 'Back at 3' })).toHaveTextContent('💬')
    unmount()
    renderName(null)
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
    expect(screen.getByText('Giulia Ferri')).toBeInTheDocument()
  })
})
