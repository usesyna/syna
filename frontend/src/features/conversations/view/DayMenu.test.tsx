import { fireEvent, render, screen } from '@testing-library/react'
import { beforeAll, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { DayMenu } from './DayMenu'

beforeAll(() => i18n.changeLanguage('en'))

it('leads from the day being read to another one', async () => {
  const onJump = vi.fn()
  render(<DayMenu label="Tuesday" onJump={onJump} />)
  const open = () => fireEvent.click(screen.getByRole('button', { name: /Tuesday/ }))

  open()
  fireEvent.click(await screen.findByRole('button', { name: 'The very beginning' }))
  expect(onJump).toHaveBeenLastCalledWith('start')

  open()
  const date = await screen.findByLabelText('A day')
  // A year being typed is not a date to go to.
  fireEvent.change(date, { target: { value: '0202-03-04' } })
  expect(onJump).toHaveBeenCalledTimes(1)
  fireEvent.change(date, { target: { value: '2026-03-04' } })
  expect(onJump).toHaveBeenLastCalledWith(new Date(2026, 2, 4))
})
