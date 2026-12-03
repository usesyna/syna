import { render, screen } from '@testing-library/react'
import type { DefaultReactSuggestionItem } from '@blocknote/react'
import { describe, expect, it, vi } from 'vitest'
import { SlashMenu } from './SlashMenu'

vi.mock('@blocknote/react', async (original) => ({
  ...(await original<typeof import('@blocknote/react')>()),
  useDictionary: () => ({ suggestion_menu: { no_items_title: 'No items' } }),
}))

const items: DefaultReactSuggestionItem[] = [
  { title: 'Heading', subtext: 'Top-level heading', group: 'Basic', onItemClick: () => {} },
  {
    title: 'Synced block',
    subtext: 'Insert from another page',
    group: 'Synced',
    onItemClick: () => {},
  },
  { title: 'New page from template', group: 'Pages', onItemClick: () => {} },
]

describe('SlashMenu', () => {
  it('shows the help of the highlighted entry under the list', () => {
    render(
      <SlashMenu items={items} selectedIndex={1} loadingState="loaded" onItemClick={() => {}} />,
    )
    const help = screen.getByText('Insert from another page')
    expect(screen.getByRole('option', { name: 'Synced block' })).toHaveAttribute(
      'aria-describedby',
      help.id,
    )
    expect(screen.queryByText('Top-level heading')).toBeNull()
  })

  it('shows no help line for an entry without one', () => {
    render(
      <SlashMenu items={items} selectedIndex={2} loadingState="loaded" onItemClick={() => {}} />,
    )
    expect(screen.queryByText('Insert from another page')).toBeNull()
    expect(screen.getByRole('option', { name: 'New page from template' })).not.toHaveAttribute(
      'aria-describedby',
    )
  })
})
