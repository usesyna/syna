import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearSessionData } from '@/api/session'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { PersonalMemorySection } from './PersonalMemorySection'

const signedIn = vi.hoisted(() => ({ id: 'ada' }))

vi.mock('@/api/hooks', async (original) => ({
  ...(await original<typeof import('@/api/hooks')>()),
  useMe: () => ({ data: { user: { id: signedIn.id } } }),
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

function mount(
  entries: ReturnType<typeof entry>[],
  read: () => Promise<Response> = async () => Response.json(entries),
  added?: Promise<void>,
) {
  const calls: { method: string; path: string; body: unknown }[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    const body = request.method === 'GET' ? null : await request.text()
    calls.push({ method: request.method, path: url.pathname, body: body ? JSON.parse(body) : null })
    if (request.method === 'GET') return read()
    if (request.method === 'POST') {
      await added
      const sent = JSON.parse(body!)
      return Response.json(entry('new', sent.workspace_id, sent.text), { status: 201 })
    }
    if (request.method === 'PATCH') {
      return Response.json(entry('b2b', 'acme', JSON.parse(body!).text))
    }
    return new Response(null, { status: 204 })
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const tree = () => (
    <QueryClientProvider client={client}>
      <Toaster>
        <PersonalMemorySection />
      </Toaster>
    </QueryClientProvider>
  )
  const { rerender } = render(tree())
  return Object.assign(calls, { client, rerender: () => rerender(tree()) })
}

describe('what Syna remembers about you', () => {
  beforeEach(async () => {
    signedIn.id = 'ada'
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

  async function signInAgain(cleared: boolean) {
    let pending = false
    const mounted = mount([], async () =>
      pending
        ? new Promise<Response>(() => {})
        : Response.json([entry('b2b', 'acme', 'I look after the B2B customers')]),
    )
    await screen.findByText('I look after the B2B customers')
    pending = true
    if (cleared) clearSessionData(mounted.client)
    signedIn.id = 'grace'
    mounted.rerender()
    await waitFor(() =>
      expect(screen.queryByText('I look after the B2B customers')).not.toBeInTheDocument(),
    )
    expect(screen.queryByText(/Nothing yet/)).not.toBeInTheDocument()
    return mounted.client
  }

  it('drops the memories of the account when its session is cleared', async () => {
    const client = await signInAgain(true)
    expect(client.getQueryData(['me', 'memory', 'ada'])).toBeUndefined()
  })

  it('never shows the memories of another account while those of the new one load', async () => {
    await signInAgain(false)
  })

  it('reads the list again once something is added after it failed to load', async () => {
    let failing = true
    const mounted = mount([], async () =>
      failing
        ? Response.json({ error: { code: 'internal', message: 'Down' } }, { status: 500 })
        : Response.json([entry('new', 'acme', 'I speak Italian')]),
    )
    await screen.findByRole('alert')
    failing = false
    fireEvent.change(screen.getByLabelText(/Something about you/), {
      target: { value: 'I speak Italian' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Remember' }))

    expect(await screen.findByText('I speak Italian')).toBeInTheDocument()
    expect(screen.getByLabelText(/Something about you/)).toHaveValue('')
    expect(mounted.filter((call) => call.method === 'GET')).toHaveLength(2)
  })

  it.each([true, false])(
    'keeps what one account adds from the next one signed in before it is saved (cleared: %s)',
    async (cleared) => {
      let save = () => {}
      const added = new Promise<void>((resolve) => (save = resolve))
      const mounted = mount([], async () => Response.json([]), added)
      await screen.findByText(/Nothing yet/)
      fireEvent.change(screen.getByLabelText(/Something about you/), {
        target: { value: 'I speak Italian' },
      })
      fireEvent.click(screen.getByRole('button', { name: 'Remember' }))
      await waitFor(() => expect(mounted.some((call) => call.method === 'POST')).toBe(true))

      if (cleared) clearSessionData(mounted.client)
      signedIn.id = 'grace'
      mounted.rerender()
      await screen.findByText(/Nothing yet/)
      expect(screen.getByLabelText(/Something about you/)).toHaveValue('')
      save()
      await waitFor(() => expect(mounted.client.isMutating()).toBe(0))

      expect(screen.queryByText('I speak Italian')).not.toBeInTheDocument()
      expect(mounted.client.getQueryData(['me', 'memory', 'grace'])).toEqual([])
      if (cleared) expect(mounted.client.getQueryData(['me', 'memory', 'ada'])).toBeUndefined()
    },
  )
})
