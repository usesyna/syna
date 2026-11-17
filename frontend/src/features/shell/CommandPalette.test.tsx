import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useEffect, useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { CommandPalette } from './CommandPalette'
import type { PaletteCommand, PaletteSearchProps } from './CommandPalette'

function Harness({
  commands,
  search,
}: {
  commands: PaletteCommand[]
  search?: (props: PaletteSearchProps) => null
}) {
  const [open, setOpen] = useState(false)
  return <CommandPalette open={open} onOpenChange={setOpen} commands={commands} search={search} />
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

  it('lists what a search source finds first, its footer last, and opens a new tab with ⌘↵', async () => {
    const user = userEvent.setup()
    const open = vi.spyOn(window, 'open').mockReturnValue(null)
    const openPage = vi.fn()
    function Source({ query, onResults }: PaletteSearchProps) {
      useEffect(() => {
        onResults(
          query
            ? {
                loading: false,
                commands: [
                  {
                    id: 'page-1',
                    label: 'Roadmap 2027',
                    group: 'Pages',
                    href: '/w/acme/p/x/pages/1',
                    onSelect: openPage,
                  },
                ],
                footer: {
                  id: 'all',
                  label: `Search everywhere for ${query}`,
                  group: 'Search',
                  onSelect: () => {},
                },
              }
            : { loading: false, commands: [] },
        )
      }, [query, onResults])
      return null
    }
    render(
      <Harness
        search={Source}
        commands={[
          { id: 'home', label: 'Home', group: 'Go to', onSelect: () => {} },
          { id: 'page-1', label: 'Roadmap 2027', group: 'Recent', onSelect: () => {} },
        ]}
      />,
    )
    await user.keyboard('{Control>}k{/Control}')
    await user.keyboard('road')
    const options = screen.getAllByRole('option').map((option) => option.textContent)
    expect(options).toEqual(['Roadmap 2027', 'Search everywhere for road'])
    await user.keyboard('{Control>}{Enter}{/Control}')
    expect(open).toHaveBeenCalledWith('/w/acme/p/x/pages/1', '_blank', 'noopener')
    expect(openPage).not.toHaveBeenCalled()
    open.mockRestore()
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

  it('puts the command that takes the typed text after what was found and its footer', async () => {
    const user = userEvent.setup()
    function Source({ query, onResults }: PaletteSearchProps) {
      useEffect(() => {
        onResults({
          loading: false,
          commands: query
            ? [{ id: 'page-1', label: 'Roadmap 2027', group: 'Pages', onSelect: () => {} }]
            : [],
          footer: query
            ? {
                id: 'all',
                label: `Search everywhere for ${query}`,
                group: 'Search',
                onSelect: () => {},
              }
            : undefined,
        })
      }, [query, onResults])
      return null
    }
    render(
      <Harness
        search={Source}
        commands={[
          {
            id: 'ask',
            label: 'Ask Syna…',
            group: 'Ask',
            withSearch: (search) => `Ask Syna: ${search}`,
            onSelect: () => {},
          },
          { id: 'roadmap-board', label: 'Roadmap board', group: 'Go to', onSelect: () => {} },
        ]}
      />,
    )
    await user.keyboard('{Control>}k{/Control}')
    await user.keyboard('road')
    const options = screen.getAllByRole('option').map((option) => option.textContent)
    expect(options).toEqual([
      'Roadmap 2027',
      'Roadmap board',
      'Search everywhere for road',
      'Ask Syna: road',
    ])
  })
})
