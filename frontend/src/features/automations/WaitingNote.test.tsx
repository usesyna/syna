import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import type { Rule } from './api'
import { WaitingNote } from './WaitingNote'

const { ask, drop } = vi.hoisted(() => ({ ask: vi.fn(), drop: vi.fn() }))

vi.mock('./api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api')>()),
  useAskWaiting: () => ({ mutate: ask, reset: vi.fn(), isPending: false, error: null }),
  useDropWaiting: () => ({ mutate: drop, reset: vi.fn(), isPending: false, error: null }),
}))

beforeEach(async () => {
  ask.mockReset()
  drop.mockReset()
  await i18n.changeLanguage('en')
})

const rule = (held: number, asked: number, can_edit = true) =>
  ({ id: 'rule', can_edit, waiting: { held, asked, per_day: 800 } }) as Rule

it('says nothing when nothing waits', () => {
  const { container } = render(<WaitingNote rule={{ ...rule(0, 0), waiting: null }} />)
  expect(container).toBeEmptyDOMElement()
})

it('says how many wait, and only who can change the rule decides', () => {
  render(<WaitingNote rule={rule(10000, 0, false)} />)
  expect(screen.getByRole('note')).toHaveTextContent('10,000 items are waiting')
  expect(screen.queryByRole('button')).toBeNull()
})

it('tells the calls and the days before asking', async () => {
  const user = userEvent.setup()
  render(<WaitingNote rule={rule(10000, 0)} />)
  await user.click(screen.getByRole('button', { name: 'Run on these too' }))
  const dialog = screen.getByRole('dialog', { name: 'Run the rule on these too?' })
  // The smallest choice comes first: all of them is asked for on purpose.
  expect(dialog).toHaveTextContent('about 100 model calls')
  await user.click(screen.getByRole('radio', { name: 'All (10,000)' }))
  expect(dialog).toHaveTextContent('about 10,000 model calls')
  expect(dialog).toHaveTextContent('about 13 days')
  expect(ask).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Run on 10,000 items' }))
  // Never more than the number shown, even if others came meanwhile.
  expect(ask).toHaveBeenLastCalledWith({ ruleId: 'rule', latest: 10000 }, expect.anything())

  await user.click(screen.getByRole('radio', { name: 'The latest 100' }))
  expect(dialog).toHaveTextContent('about 100 model calls')
  expect(dialog).toHaveTextContent('a day at most')
  await user.click(screen.getByRole('button', { name: 'Run on 100 items' }))
  expect(ask).toHaveBeenCalledWith({ ruleId: 'rule', latest: 100 }, expect.anything())
})

it('can be stopped while it works', async () => {
  const user = userEvent.setup()
  render(<WaitingNote rule={rule(9900, 100)} />)
  expect(screen.getByRole('note')).toHaveTextContent('working on 100 items')
  await user.click(screen.getByRole('button', { name: 'Stop' }))
  expect(ask).toHaveBeenCalledWith({ ruleId: 'rule', latest: 0 }, expect.anything())
})
