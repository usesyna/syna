import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { PersonalMemorySection } from './PersonalMemorySection'

vi.mock('@/api/hooks', async (original) => ({
  ...(await original<typeof import('@/api/hooks')>()),
  useWorkspaces: () => [
    { id: 'acme', name: 'Acme', role: 'editor' },
    { id: 'other', name: 'Other', role: 'viewer' },
    { id: 'guest', name: 'Visited', role: 'guest' },
  ],
}))

const entry = (id: string, workspace: string, text: string) => ({
  id,
  workspace_id: workspace,
  workspace_name: workspace === 'acme' ? 'Acme' : 'Other',
  text,
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-01T10:00:00Z',
})

function mount(entries: ReturnType<typeof entry>[]) {
  const calls: { method: string; path: string; body: unknown }[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    const body = request.method === 'GET' ? null : await request.text()
    calls.push({ method: request.method, path: url.pathname, body: body ? JSON.parse(body) : null })
    if (request.method === 'GET') return Response.json(entries)
    if (request.method === 'POST') {
      const sent = JSON.parse(body!)
      return Response.json(entry('new', sent.workspace_id, sent.text), { status: 201 })
    }
    if (request.method === 'PATCH') {
      return Response.json(entry('b2b', 'acme', JSON.parse(body!).text))
    }
    return new Response(null, { status: 204 })
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <Toaster>
        <PersonalMemorySection />
      </Toaster>
    </QueryClientProvider>,
  )
  return calls
}

describe('what Syna remembers about you', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('lists the memories by workspace, and offers only the workspaces the person reads', async () => {
    mount([entry('b2b', 'acme', 'I look after the B2B customers')])
    expect(await screen.findByText('I look after the B2B customers')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Acme' })).toBeInTheDocument()
    const options = within(screen.getByLabelText('Workspace')).getAllByRole('option')
    expect(options.map((option) => option.textContent)).toEqual(['Acme', 'Other'])
  })

  it('says how to start when nothing is remembered', async () => {
    mount([])
    expect(await screen.findByText(/Nothing yet/)).toBeInTheDocument()
  })

  it('remembers, changes and forgets', async () => {
    const calls = mount([entry('b2b', 'acme', 'I look after the B2B customers')])
    await screen.findByText('I look after the B2B customers')

    fireEvent.change(screen.getByLabelText('Workspace'), { target: { value: 'other' } })
    fireEvent.change(screen.getByLabelText(/Something about you/), {
      target: { value: '  I speak Italian  ' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Remember' }))
    expect(await screen.findByText('I speak Italian')).toBeInTheDocument()
    expect(calls.find((call) => call.method === 'POST')?.body).toEqual({
      workspace_id: 'other',
      text: 'I speak Italian',
    })

    const row = screen.getByText('I look after the B2B customers').closest('li')!
    fireEvent.click(within(row).getByRole('button', { name: 'Edit' }))
    fireEvent.change(screen.getByLabelText('What Syna remembers'), {
      target: { value: 'I look after the B2B and B2G customers' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('I look after the B2B and B2G customers')).toBeInTheDocument()

    fireEvent.click(
      screen.getByRole('button', { name: 'Forget “I look after the B2B and B2G customers”' }),
    )
    await waitFor(() =>
      expect(screen.queryByText('I look after the B2B and B2G customers')).not.toBeInTheDocument(),
    )
    expect(calls.at(-1)).toMatchObject({ method: 'DELETE', path: '/api/v1/me/memory/b2b' })
  })
})
