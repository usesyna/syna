import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { typedIn } from './fieldTyping'

vi.mock('@/lib/server', async (original) => ({
  ...(await original<typeof import('@/lib/server')>()),
  inApp: true,
}))

const field = () => screen.getByRole<HTMLInputElement>('textbox')

it('tells what was typed from the words of others, wherever it is', async () => {
  render(<input defaultValue="Salary of Anna" />)
  await userEvent.type(field(), ' now', { initialSelectionStart: 14 })
  await userEvent.type(field(), 'New ', { initialSelectionStart: 0, initialSelectionEnd: 0 })
  expect(field()).toHaveValue('New Salary of Anna now')
  expect(typedIn('New Salary of Anna now')).toBe('New  …  now')
  // The value of a save that fails later is still known.
  expect(typedIn('Salary of Anna now')).toBe('now')
  expect(typedIn('Something else')).toBeNull()
})

it('takes all of what replaces the words of others', async () => {
  render(<input defaultValue="Old name" />)
  await userEvent.type(field(), 'Plan', { initialSelectionStart: 0, initialSelectionEnd: 8 })
  expect(typedIn('Plan')).toBe('Plan')
})

it('does not take for typed what is pasted among the words of others', async () => {
  render(<input defaultValue="Of " />)
  await userEvent.click(field())
  await userEvent.paste('others')
  expect(typedIn('Of others')).toBe('')
})

it('takes all of a field that was empty, and nothing of a value that came from elsewhere', async () => {
  render(<input />)
  await userEvent.click(field())
  await userEvent.paste('Pasted')
  expect(typedIn('Pasted')).toBe('Pasted')
  fireEvent.input(field(), { target: { value: '' } })
  field().value = 'Written by others'
  await userEvent.type(field(), '!', { initialSelectionStart: 17 })
  expect(typedIn('Written by others!')).toBe('!')
})
