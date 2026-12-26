import { cleanup, render, renderHook, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { isLastDay, today, useUntilWords } from './ends'
import { onto, useChangeWords } from './groups'
import type { GroupChange, GroupState } from './groups'
import { Until } from './Until'

const names: Record<string, string> = { sara: 'Sara', luca: 'Luca' }
const levels = [{ id: 'l', name: 'Riservato', rank: 20, color: 'amber' }]

type Effect = GroupChange['effects'][number]
const effect = (part: Partial<Effect>): Effect => ({
  gains: true,
  what: 'project',
  project_id: 'p',
  project_name: 'Offerte',
  role: 'editor',
  clearance_rank: null,
  action: null,
  user_ids: ['sara'],
  ...part,
})

beforeEach(() => i18n.changeLanguage('it'))
afterEach(async () => {
  cleanup()
  await i18n.changeLanguage('en')
})

describe('changes on a group somebody else saved meanwhile', () => {
  const person = (user_id: string, ends_on: string | null = null) => ({
    user_id,
    is_responsible: false,
    ends_on,
  })
  const base: GroupState = {
    name: 'Vendite',
    role: null,
    clearance_rank: null,
    people: [person('sara'), person('luca')],
    projects: [{ project_id: 'p', role: 'viewer' }],
  }

  it('keeps both', () => {
    const state: GroupState = {
      ...base,
      name: 'Commerciale',
      people: [person('sara'), person('mia')],
      projects: [{ project_id: 'p', role: 'editor' }],
    }
    const now: GroupState = {
      ...base,
      clearance_rank: 20,
      people: [person('sara', '2027-03-31'), person('luca'), person('nora')],
      projects: [...base.projects!, { project_id: 'q', role: 'viewer' }],
    }
    expect(onto({ base, state }, now)).toEqual({
      name: 'Commerciale',
      role: null,
      clearance_rank: 20,
      people: [person('sara', '2027-03-31'), person('nora'), person('mia')],
      projects: [
        { project_id: 'p', role: 'editor' },
        { project_id: 'q', role: 'viewer' },
      ],
    })
  })

  it('never brings back who was taken out, and leaves theirs where both changed one thing', () => {
    const state = { ...base, people: [person('sara', '2027-01-31'), person('luca', '2027-01-31')] }
    const now = { ...base, people: [person('sara', '2027-03-31')] }
    expect(onto({ base, state }, now).people).toEqual([person('sara', '2027-03-31')])
  })

  it('takes out who is taken out here, also when the other let them stay longer', () => {
    const state = { ...base, people: [person('luca')], projects: [] }
    const now = {
      ...base,
      people: [person('sara', '2027-03-31'), person('luca')],
      projects: [{ project_id: 'p', role: 'editor' as const }],
    }
    const both = onto({ base, state }, now)
    expect(both.people).toEqual([person('luca')])
    expect(both.projects).toEqual([])
  })
})

describe('what a change does', () => {
  const words = (effects: Effect[]) => {
    const { result } = renderHook(() => useChangeWords((id) => names[id], levels))
    return result.current({ effects, people: 0, confirm: 'x' }).map((one) => one.text)
  }

  it('names a few people and counts many', () => {
    const many = Array.from({ length: 14 }, (_, index) => `p${index}`)
    expect(
      words([
        effect({ user_ids: many }),
        effect({ gains: false, role: null, project_name: 'Listini', user_ids: ['sara', 'luca'] }),
      ]),
    ).toEqual([
      '14 persone apriranno Offerte e potranno scrivere.',
      'Sara e Luca non apriranno più Listini.',
    ])
  })

  it('says once what is the same for several projects', () => {
    expect(words([effect({}), effect({ project_id: 'q', project_name: 'Fiera' })])).toEqual([
      'Sara aprirà Offerte e Fiera e potrà scrivere.',
    ])
  })

  it('never hides a person it cannot name', () => {
    expect(words([effect({ user_ids: ['sara', 'gone'] })])[0]).toMatch(/^2 persone/)
  })
})

describe('an end', () => {
  const zone = 'Europe/Rome'
  afterEach(() => vi.useRealTimers())

  it('is a day where the workspace is, not where the browser is', () => {
    // Tuesday in Tokyo, still Monday in Los Angeles.
    vi.useFakeTimers({ now: new Date('2027-03-02T02:00:00Z') })
    expect(today('America/Los_Angeles')).toBe('2027-03-01')
    expect(isLastDay('2027-03-01', 'America/Los_Angeles')).toBe(true)
    expect(isLastDay('2027-03-01', 'Asia/Tokyo')).toBe(false)
    // As far as the server goes: 3660 days.
    expect(isLastDay('2037-03-08', 'America/Los_Angeles')).toBe(true)
    expect(isLastDay('2037-03-09', 'America/Los_Angeles')).toBe(false)
  })

  it('reads as Italian says it', () => {
    const { result } = renderHook(() => useUntilWords())
    const year = new Date().getFullYear()
    expect(result.current(`${year}-03-31`)).toBe('fino al 31 marzo')
    expect(result.current(`${year}-03-08`)).toBe("fino all'8 marzo")
    expect(result.current(`${year + 1}-03-31`)).toBe(`fino al 31 marzo ${year + 1}`)
  })

  it('is saved when the field is left, never a day gone by', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<Until value={null} of="Sara" zone={zone} onChange={onChange} />)
    await user.click(screen.getByRole('button'))
    const field = screen.getByLabelText('Ultimo giorno: Sara')
    await user.type(field, '2020-01-01')
    await user.tab()
    expect(screen.getByRole('alert')).toBeTruthy()
    expect(onChange).not.toHaveBeenCalled()
    await user.clear(field)
    await user.type(field, today(zone))
    await user.type(field, '{Enter}')
    expect(onChange).toHaveBeenCalledExactlyOnceWith(today(zone))
  })

  it('is taken away with one press', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<Until value="2099-03-31" of="Sara" zone={zone} onChange={onChange} />)
    await user.click(screen.getByRole('button'))
    await user.click(screen.getByRole('button', { name: 'Senza fine' }))
    expect(onChange).toHaveBeenCalledExactlyOnceWith(null)
  })
})
