import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Markdown } from './Markdown'

describe('Markdown', () => {
  it('renders formatting but never raw HTML or script links', () => {
    const { container } = render(
      <Markdown>
        {
          '**Bold** and [safe](https://example.com) and [bad](javascript:alert(1))\n\n<script>alert(1)</script><img src="https://tracker.example/p.gif">\n\n![logo](https://tracker.example/logo.png)'
        }
      </Markdown>,
    )
    expect(container.querySelector('strong')).toHaveTextContent('Bold')
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
    const safe = screen.getByRole('link', { name: 'safe' })
    expect(safe).toHaveAttribute('href', 'https://example.com')
    expect(safe).toHaveAttribute('rel', 'noopener noreferrer nofollow')
    expect(screen.getByText('bad').closest('a')?.getAttribute('href') ?? '').not.toMatch(
      /javascript/i,
    )
    expect(screen.getByText('Image: logo')).toBeInTheDocument()
  })
})
