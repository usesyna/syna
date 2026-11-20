import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { AppearancePage } from './AppearancePage'

vi.mock('./AdminPage', () => ({
  AdminPage: ({ children }: { children: ReactNode }) => <>{children}</>,
}))

const INSTANCE = { palette: 'pine', font_pair: 'syna' }

function stubApi() {
  const send = vi.fn<typeof fetch>().mockImplementation((input) => {
    const request = input as Request
    const body =
      request.method === 'PATCH' ? { ...INSTANCE, font_pair: 'editorial' } : { ...INSTANCE }
    return Promise.resolve(
      new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } }),
    )
  })
  vi.stubGlobal('fetch', send)
  return send
}

function renderPage() {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <Toaster>
        <AppearancePage />
      </Toaster>
    </QueryClientProvider>,
  )
}

describe('AppearancePage font', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    delete document.documentElement.dataset.font
    localStorage.clear()
  })

  it('offers the four pairs, each previewed in its own fonts, with the current one checked', async () => {
    stubApi()
    renderPage()
    const group = await screen.findByRole('radiogroup', { name: 'Font' })
    const radios = Array.from(group.querySelectorAll('input[type="radio"]'))
    expect(radios.map((radio) => (radio as HTMLInputElement).value)).toEqual([
      'syna',
      'inter',
      'editorial',
      'system',
    ])
    expect(screen.getByRole('radio', { name: /^Syna/ })).toBeChecked()
    for (const pair of ['syna', 'inter', 'editorial', 'system']) {
      const preview = group.querySelector(`[data-font-preview="${pair}"]`)
      expect(preview).toHaveTextContent('Notes that find each other')
    }
  })

  it('saves the pair the admin picks and applies it at once', async () => {
    const send = stubApi()
    renderPage()
    await userEvent.click(await screen.findByRole('radio', { name: /^Editorial/ }))
    await waitFor(() => expect(document.documentElement.dataset.font).toBe('editorial'))
    const patch = send.mock.calls
      .map((call) => call[0] as Request)
      .find((r) => r.method === 'PATCH')
    expect(patch).toBeDefined()
    expect(await patch!.json()).toEqual({ font_pair: 'editorial' })
    expect(localStorage.getItem('syna.font')).toBe('editorial')
  })
})
