import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeAll, describe, expect, it } from 'vitest'
import '@/i18n'
import { ThemeProvider } from '@/lib/theme'
import { ThemeToggle } from './ThemeToggle'

beforeAll(() => {
  window.matchMedia ??= ((query: string) => ({
    matches: false,
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  })) as unknown as typeof window.matchMedia
})

describe('ThemeToggle', () => {
  it('applies the chosen theme to the html element', async () => {
    render(
      <ThemeProvider>
        <ThemeToggle />
      </ThemeProvider>,
    )
    await userEvent.selectOptions(screen.getByRole('combobox'), 'dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(localStorage.getItem('syna.theme')).toBe('dark')
  })
})
