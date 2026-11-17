import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { CommandPalette } from './CommandPalette'
import type { PaletteCommand } from './CommandPalette'

function Harness({ commands }: { commands: PaletteCommand[] }) {
  const [open, setOpen] = useState(false)
  return <CommandPalette open={open} onOpenChange={setOpen} commands={commands} />
}

describe('CommandPalette', () => {
  it('opens with Ctrl+K or ⌘K, lists commands and closes with Escape', async () => {
    const user = userEvent.setup()
    const commands: PaletteCommand[] = [
      { id: 'home', label: 'Home', group: 'Go to', onSelect: () => {} },
      { id: 'roadmap', label: 'Roadmap', group: 'Pages', onSelect: () => {} },
    ]
    render(<Harness commands={commands} />)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

    await user.keyboard('{Control>}k{/Control}')
    expect(screen.getByRole('dialog', { name: 'Search or jump to' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Home' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Roadmap' })).toBeInTheDocument()

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

    await user.keyboard('{Meta>}k{/Meta}')
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('filters as you type and runs the chosen command', async () => {
    const user = userEvent.setup()
    const openRoadmap = vi.fn()
    render(
      <Harness
        commands={[
          { id: 'home', label: 'Home', group: 'Go to', onSelect: () => {} },
          { id: 'roadmap', label: 'Roadmap', group: 'Pages', onSelect: openRoadmap },
        ]}
      />,
    )
    await user.keyboard('{Control>}k{/Control}')
    await user.keyboard('roadm')
    expect(screen.queryByRole('option', { name: 'Home' })).not.toBeInTheDocument()
    await user.keyboard('{Enter}')
    expect(openRoadmap).toHaveBeenCalledOnce()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('offers a command named after the typed text, and hands the text over', async () => {
    const user = userEvent.setup()
    const ask = vi.fn()
    render(
      <Harness
        commands={[
          { id: 'home', label: 'Home', group: 'Go to', onSelect: () => {} },
          {
            id: 'ask',
            label: 'Ask Syna…',
            group: 'Ask',
            withSearch: (search) => `Ask Syna: ${search}`,
            onSelect: ask,
          },
        ]}
      />,
    )
    await user.keyboard('{Control>}k{/Control}')
    await user.keyboard('when do we ship')
    await user.click(screen.getByRole('option', { name: 'Ask Syna: when do we ship' }))
    expect(ask).toHaveBeenCalledWith('when do we ship')
  })
})
