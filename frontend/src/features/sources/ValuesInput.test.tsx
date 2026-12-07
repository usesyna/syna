import { render, screen } from '@testing-library/react'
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
