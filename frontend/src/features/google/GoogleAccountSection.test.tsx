import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { GoogleAccountSection } from './GoogleAccountSection'

const CONNECTED = {
  connected: true,
  email: 'nora@gmail.com',
  scopes: ['openid', 'https://www.googleapis.com/auth/meetings.space.created'],
  meet: true,
  connected_at: '2026-12-01T10:00:00Z',
}
const NONE = { connected: false, email: null, scopes: [], meet: false, connected_at: null }

function mount(capabilities: string[], account: object) {
  const sent: string[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    sent.push(`${request.method} ${url.pathname}`)
    if (url.pathname.endsWith('/instance')) return Response.json({ capabilities, services: {} })
    if (request.method === 'DELETE') return new Response(null, { status: 204 })
    return Response.json(account)
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/settings/you/profile']}>
        <Toaster>
          <GoogleAccountSection />
        </Toaster>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { sent, view }
}

describe('GoogleAccountSection', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('offers to connect, coming back to the same page', async () => {
    mount(['google_sign_in'], NONE)
    const link = await screen.findByRole('link', { name: 'Connect Google' })
    expect(link).toHaveAttribute('href', '/api/v1/google/connect?next=%2Fsettings%2Fyou%2Fprofile')
    expect(screen.getByText('No Google account connected.')).toBeVisible()
  })

  it('shows the connected account and disconnects it', async () => {
    const { sent } = mount(['google_sign_in'], CONNECTED)
    expect(await screen.findByText('nora@gmail.com')).toBeVisible()
    expect(screen.getByText('Syna can create Google Meet meetings for your calls.')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }))
    expect(await screen.findByText('No Google account connected.')).toBeVisible()
    expect(sent).toContain('DELETE /api/v1/google/account')
  })

  it('is hidden where the server has no Google sign-in, unless an account is still connected', async () => {
    const { sent, view } = mount([], NONE)
    await waitFor(() => expect(sent).toContain('GET /api/v1/google/account'))
    expect(screen.queryByRole('heading', { name: 'Google account' })).toBeNull()
    view.unmount()
    vi.unstubAllGlobals()

    mount([], CONNECTED)
    expect(await screen.findByText('nora@gmail.com')).toBeVisible()
    expect(screen.queryByRole('link', { name: 'Connect again' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Disconnect' })).toBeVisible()
  })
})
