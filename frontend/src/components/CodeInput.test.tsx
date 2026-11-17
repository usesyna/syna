import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { FormField } from './ui/FormField'
import { CodeInput, digitsOf } from './CodeInput'

function Harness({ onComplete }: { onComplete: (value: string) => void }) {
  const [value, setValue] = useState('')
  return (
    <FormField label="Code">
      <CodeInput value={value} onValueChange={setValue} onComplete={onComplete} />
    </FormField>
  )
}

describe('digitsOf', () => {
  it('keeps the first six digits of whatever was pasted', () => {
    expect(digitsOf('123 456')).toBe('123456')
    expect(digitsOf('12-34-56-78')).toBe('123456')
    expect(digitsOf('ab12')).toBe('12')
  })
})

describe('CodeInput', () => {
  it('is one labelled field that suggests a one-time code to password managers', () => {
    render(<Harness onComplete={() => {}} />)
    const input = screen.getByRole('textbox', { name: 'Code' })
    expect(input).toHaveAttribute('autocomplete', 'one-time-code')
    expect(input).toHaveAttribute('inputmode', 'numeric')
  })

  it('completes once, after the sixth typed digit', async () => {
    const onComplete = vi.fn()
    render(<Harness onComplete={onComplete} />)
    const input = screen.getByRole('textbox', { name: 'Code' })
    await userEvent.type(input, '12345')
    expect(onComplete).not.toHaveBeenCalled()
    await userEvent.type(input, '6')
    expect(onComplete).toHaveBeenCalledExactlyOnceWith('123456')
  })

  it('accepts a pasted code with spaces', async () => {
    const onComplete = vi.fn()
    render(<Harness onComplete={onComplete} />)
    await userEvent.click(screen.getByRole('textbox', { name: 'Code' }))
    await userEvent.paste('482 913')
    expect(onComplete).toHaveBeenCalledExactlyOnceWith('482913')
  })

  it('ignores anything that is not a digit', async () => {
    render(<Harness onComplete={() => {}} />)
    const input = screen.getByRole('textbox', { name: 'Code' })
    await userEvent.type(input, 'a1b2')
    expect(input).toHaveValue('12')
  })
})
