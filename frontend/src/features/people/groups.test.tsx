import { cleanup, render, renderHook, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { today, useUntilWords } from './ends'
import { useChangeWords } from './groups'
import type { GroupChange } from './groups'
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
  user_ids: ['sara'],
  ...part,
})

beforeEach(() => i18n.changeLanguage('it'))
afterEach(async () => {
  cleanup()
  await i18n.changeLanguage('en')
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
    render(<Until value={null} of="Sara" onChange={onChange} />)
    await user.click(screen.getByRole('button'))
    const field = screen.getByLabelText('Ultimo giorno: Sara')
    await user.type(field, '2020-01-01')
    await user.tab()
    expect(screen.getByRole('alert')).toBeTruthy()
    expect(onChange).not.toHaveBeenCalled()
    await user.clear(field)
    await user.type(field, today())
    await user.type(field, '{Enter}')
    expect(onChange).toHaveBeenCalledExactlyOnceWith(today())
  })

  it('is taken away with one press', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<Until value="2099-03-31" of="Sara" onChange={onChange} />)
    await user.click(screen.getByRole('button'))
    await user.click(screen.getByRole('button', { name: 'Senza fine' }))
    expect(onChange).toHaveBeenCalledExactlyOnceWith(null)
  })
})
