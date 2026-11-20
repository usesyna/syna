import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Avatar } from './Avatar'

describe('Avatar with an icon', () => {
  it('draws the emoji of a project in place of the initials and keeps its name', () => {
    render(<Avatar name="Atlas Platform" icon="🚀" shape="square" />)
    const mark = screen.getByRole('img', { name: 'Atlas Platform' })
    expect(mark).toHaveTextContent('🚀')
    expect(mark).not.toHaveTextContent('A')
  })

  it('hides a decorative mark from assistive technology', () => {
    const { container } = render(
      <Avatar name="Atlas Platform" icon="🚀" shape="square" decorative />,
    )
    expect(screen.queryByRole('img')).toBeNull()
    expect(container.firstElementChild).toHaveAttribute('aria-hidden', 'true')
  })

  it('falls back to the initials without an icon, and ignores it on a person', () => {
    const { rerender } = render(<Avatar name="Atlas Platform" icon={null} shape="square" />)
    expect(screen.getByRole('img', { name: 'Atlas Platform' })).toHaveTextContent('A')
    rerender(<Avatar name="Ada Lovelace" icon="🚀" />)
    expect(screen.getByRole('img', { name: 'Ada Lovelace' })).toHaveTextContent('AL')
  })
})
