import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeEach, expect, it } from 'vitest'
import i18n from '@/i18n'
import { ValuesInput } from './ValuesInput'

beforeEach(() => i18n.changeLanguage('en'))

function Field({ start = '' }: { start?: string }) {
  const [value, setValue] = useState(start)
  return (
    <>
      <ValuesInput id="values" value={value} onChange={setValue} />
      <output>{value}</output>
    </>
  )
}

it('puts a pasted list in place of the selected text', async () => {
  const user = userEvent.setup()
  render(<Field />)
  const input = screen.getByRole<HTMLInputElement>('textbox')
  await user.type(input, 'abXYcd')
  input.setSelectionRange(2, 4)
  await user.paste('1,2')
  expect(screen.getByRole('button', { name: 'Remove ab1' })).toBeInTheDocument()
  expect(input).toHaveValue('2cd')
  expect(screen.getByRole('status')).toHaveTextContent('ab1, 2cd')
})

it('leaves Enter, commas and Backspace to an input method while it composes', () => {
  render(<Field start="infra" />)
  const input = screen.getByRole('textbox')
  fireEvent.compositionStart(input)
  fireEvent.change(input, { target: { value: 'にほ,' } })
  // A comma typed while composing closes nothing yet.
  expect(screen.queryByRole('button', { name: 'Remove にほ' })).toBeNull()
  fireEvent.keyDown(input, { key: 'Enter', isComposing: true })
  fireEvent.keyDown(input, { key: 'Enter', keyCode: 229 })
  expect(input).toHaveValue('にほ,')
  fireEvent.change(input, { target: { value: '' } })
  fireEvent.keyDown(input, { key: 'Backspace', isComposing: true })
  expect(screen.getByRole('button', { name: 'Remove infra' })).toBeInTheDocument()
  fireEvent.change(input, { target: { value: '日本' } })
  fireEvent.compositionEnd(input)
  expect(input).toHaveValue('日本')
  // Once composed, Enter closes the value again.
  fireEvent.keyDown(input, { key: 'Enter' })
  expect(screen.getByRole('button', { name: 'Remove 日本' })).toBeInTheDocument()
})
