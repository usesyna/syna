import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { recentEmoji } from '@/features/conversations/emoji/data'
import { IconPicker } from './IconPicker'

function Harness({
  initial,
  onChange,
}: {
  initial: string | null
  onChange: (icon: string | null) => void
}) {
  const [value, setValue] = useState(initial)
  return (
    <IconPicker
      value={value}
      onChange={(icon) => {
        setValue(icon)
        onChange(icon)
      }}
    >
      <button type="button">{value ?? 'Add icon'}</button>
    </IconPicker>
  )
}

function renderPicker(initial: string | null = null) {
  const onChange = vi.fn()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <Harness initial={initial} onChange={onChange} />
    </QueryClientProvider>,
  )
  return onChange
}

describe('IconPicker', () => {
  beforeEach(() => localStorage.clear())

  it('offers the suggestions first and remembers a choice apart from conversations', async () => {
    const onChange = renderPicker()
    await userEvent.click(screen.getByRole('button', { name: 'Add icon' }))
    const dialog = await screen.findByRole('dialog', { name: 'Icon' })
    const suggested = await within(dialog).findByRole('group', { name: 'Suggested' })
    await userEvent.click(within(suggested).getAllByRole('option')[0]!)
    expect(onChange).toHaveBeenCalledWith('📄')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(recentEmoji('syna.icon.recent')).toEqual(['📄'])
    expect(recentEmoji()).toEqual([])
  })

  it('finds an emoji by name and picks it with Enter', async () => {
    const onChange = renderPicker()
    await userEvent.click(screen.getByRole('button', { name: 'Add icon' }))
    const dialog = await screen.findByRole('dialog', { name: 'Icon' })
    await within(dialog).findByRole('group', { name: 'Smileys and emotion' })
    await userEvent.keyboard('rocket')
    await within(dialog).findByRole('option', { name: 'rocket' })
    await userEvent.keyboard('{Enter}')
    expect(onChange).toHaveBeenCalledWith('🚀')
  })

  it('Random sets an emoji and stays open; Remove clears the icon', async () => {
    const onChange = renderPicker('🚀')
    await userEvent.click(screen.getByRole('button', { name: '🚀' }))
    const dialog = await screen.findByRole('dialog', { name: 'Icon' })
    const random = within(dialog).getByRole('button', { name: 'Random' })
    await vi.waitFor(() => expect(random).toBeEnabled())
    await userEvent.click(random)
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange.mock.calls[0]![0]).toEqual(expect.any(String))
    expect(screen.getByRole('dialog', { name: 'Icon' })).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove' }))
    expect(onChange).toHaveBeenLastCalledWith(null)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
