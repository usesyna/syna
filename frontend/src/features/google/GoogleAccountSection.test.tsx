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
  calendar: false,
  connected_at: '2026-12-01T10:00:00Z',
}
const NONE = {
  connected: false,
  email: null,
  scopes: [],
  meet: false,
  calendar: false,
  connected_at: null,
}

function mount(capabilities: string[], account: object, revocation = 'pending') {
  const sent: string[] = []
  const bodies: unknown[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    sent.push(`${request.method} ${url.pathname}`)
    if (url.pathname.endsWith('/instance')) return Response.json({ capabilities, services: {} })
    if (request.method === 'DELETE') return Response.json({ revocation })
    if (request.method === 'POST') {
      bodies.push(await request.json())
      return Response.json(
        { detail: 'No', code: 'google.not_configured', params: {} },
        { status: 409 },
      )
    }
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
  return { sent, bodies, view }
}

describe('GoogleAccountSection', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('starts connecting with a request, coming back to the same page', async () => {
    const { sent, bodies } = mount(['google_sign_in'], NONE)
    expect(await screen.findByText('No Google account connected.')).toBeVisible()
    // A button, never a link another site could make the browser follow.
    expect(screen.queryByRole('link', { name: 'Connect Google' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Connect Google' }))
    await waitFor(() => expect(sent).toContain('POST /api/v1/google/connect'))
    expect(bodies).toEqual([{ next: '/settings/you/profile' }])
    // A refusal is said in place.
    expect(await screen.findByRole('alert')).toBeVisible()
  })

  it('shows the connected account and disconnects it', async () => {
    const { sent } = mount(['google_sign_in'], CONNECTED)
    expect(await screen.findByText('nora@gmail.com')).toBeVisible()
    expect(screen.getByText('Syna can create Google Meet meetings for your calls.')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }))
    expect(await screen.findByText('No Google account connected.')).toBeVisible()
    expect(sent).toContain('DELETE /api/v1/google/account')
    // Google has not confirmed: the person is told Syna keeps asking.
    expect(await screen.findByText(/Google hasn't confirmed yet/)).toBeVisible()
  })

  it.each([
    ['revoked', null],
    ['shared', /Someone else here connected the same Google account/],
    ['abandoned', /couldn't ask Google to end the access/],
  ])('says what became of the access when it was %s', async (revocation, said) => {
    mount(['google_sign_in'], CONNECTED, revocation)
    fireEvent.click(await screen.findByRole('button', { name: 'Disconnect' }))
    expect(await screen.findByText('Google account disconnected')).toBeVisible()
    // Retries are promised only while Syna keeps asking Google.
    expect(screen.queryByText(/Syna keeps asking/)).toBeNull()
    if (said) expect(screen.getByText(said)).toBeVisible()
  })

  it('asks for calendar access on top of what the account allows', async () => {
    const { sent, bodies } = mount(['google_sign_in'], CONNECTED)
    fireEvent.click(await screen.findByRole('button', { name: 'Allow calendar access' }))
    await waitFor(() => expect(sent).toContain('POST /api/v1/google/connect'))
    expect(bodies).toEqual([{ next: '/settings/you/profile', features: ['calendar'] }])
  })

  it('says when the calendar can be read, and connects with it from the start', async () => {
    const { view } = mount(['google_sign_in'], { ...CONNECTED, calendar: true })
    expect(
      await screen.findByText('Your Google Calendar connections can read your calendar.'),
    ).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Allow calendar access' })).toBeNull()
    view.unmount()
    vi.unstubAllGlobals()

    const { bodies } = mount(['google_sign_in'], NONE)
    fireEvent.click(await screen.findByRole('button', { name: 'Connect with calendar access' }))
    await waitFor(() =>
      expect(bodies).toEqual([{ next: '/settings/you/profile', features: ['meet', 'calendar'] }]),
    )
  })

  it('is hidden where the server has no Google sign-in, unless an account is still connected', async () => {
    const { sent, view } = mount([], NONE)
    await waitFor(() => expect(sent).toContain('GET /api/v1/google/account'))
    expect(screen.queryByRole('heading', { name: 'Google account' })).toBeNull()
    view.unmount()
    vi.unstubAllGlobals()

    mount([], CONNECTED)
    expect(await screen.findByText('nora@gmail.com')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Connect again' })).toBeNull()
    // Syna cannot create meetings without Google on the server, whatever the grant allows.
    expect(screen.queryByText('Syna can create Google Meet meetings for your calls.')).toBeNull()
    expect(screen.getByRole('button', { name: 'Disconnect' })).toBeVisible()
  })
})
