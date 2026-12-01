import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'

// The API client keeps the fetch it was made with: replace it before anything is imported.
const fetchMock = vi.hoisted(() => {
  const mock = vi.fn<(input: Request) => Promise<Response>>()
  globalThis.fetch = mock as unknown as typeof fetch
  return mock
})
import { AddressField } from './AddressField'
import { useCaptureAddress, useRenewCaptureAddress } from './api'

beforeAll(async () => {
  await i18n.changeLanguage('en')
})

afterEach(() => {
  fetchMock.mockReset()
})

function json(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })
}

function Mine() {
  return (
    <AddressField
      query={useCaptureAddress()}
      renew={useRenewCaptureAddress()}
      replaceBody="Gone at once."
    />
  )
}

function renderMine() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <Mine />
    </QueryClientProvider>,
  )
}

describe('a capture address', () => {
  it('says so when the instance has no mail domain', async () => {
    fetchMock.mockResolvedValueOnce(json({ enabled: false, address: null, last_used_at: null }))
    renderMine()
    expect(await screen.findByText(/not set up on this instance/)).toBeTruthy()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('is made on request, then shown to copy', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ enabled: true, address: null, last_used_at: null }))
      .mockResolvedValueOnce(
        json({ enabled: true, address: 'capture+abc@in.example.com', last_used_at: null }),
      )
    renderMine()
    fireEvent.click(await screen.findByRole('button', { name: 'Get my capture address' }))

    const field = await screen.findByLabelText('Your capture address')
    expect((field as HTMLInputElement).value).toBe('capture+abc@in.example.com')
    expect(screen.getByText('No mail received yet')).toBeTruthy()
    const [, made] = fetchMock.mock.calls.map(([request]) => request)
    expect(made?.method).toBe('POST')
    expect(made?.url).toMatch(/\/api\/v1\/capture\/address$/)
  })
})
