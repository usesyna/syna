import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeAll, describe, expect, it } from 'vitest'
import { ThemeProvider, useTheme } from './theme'

beforeAll(() => {
  window.matchMedia ??= ((query: string) => ({
    matches: false,
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  })) as unknown as typeof window.matchMedia
})

function Transparency() {
  const { transparency, setTransparency } = useTheme()
  return (
    <button
      type="button"
      onClick={() => setTransparency(transparency === 'reduced' ? 'system' : 'reduced')}
    >
      {transparency}
    </button>
  )
}

describe('transparency preference', () => {
  it('turns glass solid on the html element and remembers it in this browser', async () => {
    render(
      <ThemeProvider>
        <Transparency />
      </ThemeProvider>,
    )
    const button = screen.getByRole('button', { name: 'system' })
    expect(document.documentElement.dataset.transparency).toBeUndefined()

    await userEvent.click(button)
    expect(document.documentElement.dataset.transparency).toBe('reduced')
    expect(localStorage.getItem('syna.transparency')).toBe('reduced')

    await userEvent.click(screen.getByRole('button', { name: 'reduced' }))
    expect(document.documentElement.dataset.transparency).toBeUndefined()
    expect(localStorage.getItem('syna.transparency')).toBeNull()
  })
})

it('follows a theme changed in another tab or in the other half', () => {
  render(
    <ThemeProvider>
      <span />
    </ThemeProvider>,
  )
  expect(document.documentElement.dataset.theme).toBe('light')
  localStorage.setItem('syna.theme', 'dark')
  act(() => void window.dispatchEvent(new StorageEvent('storage', { key: 'syna.theme' })))
  expect(document.documentElement.dataset.theme).toBe('dark')
  localStorage.removeItem('syna.theme')
})
