import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { StatusPage } from './StatusPage'
import type { InstanceStatus } from './status'

vi.mock('./AdminPage', () => ({
  AdminPage: ({ children }: { children: ReactNode }) => <>{children}</>,
}))

const STATUS: InstanceStatus = {
  worker: { running: true, workers: [{ id: 1, last_heartbeat: '2026-11-17T10:00:00Z' }] },
  queue: [],
  failed_jobs: [],
  migrations: { current: ['abc'], expected: ['abc'], up_to_date: true },
  storage: {
    attachments: 2,
    bytes: 2048,
    trashed_bytes: 0,
    workspaces: [
      {
        workspace_id: '5b1d2f7e-0000-4000-8000-000000000001',
        name: 'Acme',
        kind: 'company',
        attachments: 2,
        bytes: 2048,
        trashed_bytes: 0,
      },
      {
        workspace_id: '5b1d2f7e-0000-4000-8000-000000000002',
        name: 'Daniel Okafor',
        kind: 'personal',
        attachments: 0,
        bytes: 0,
        trashed_bytes: 0,
      },
    ],
    disk_free_bytes: 50,
    disk_total_bytes: 100,
  },
  sections: {},
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function mount(client: QueryClient) {
  return render(
    <QueryClientProvider client={client}>
      <StatusPage />
    </QueryClientProvider>,
  )
}

function newClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } })
}

async function refresh(client: QueryClient) {
  await client.refetchQueries({ queryKey: ['instance', 'status'] })
}

describe('StatusPage', () => {
  afterEach(() => {
    cleanup()
    vi.unstubAllGlobals()
  })

  it.each([
    ['en', 'Personal'],
    ['it', 'Personale'],
  ])('marks a personal workspace in the storage table (%s)', async (language, marker) => {
    await i18n.changeLanguage(language)
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValue(json(STATUS)))
    mount(newClient())
    const [mark] = await screen.findAllByText(marker)
    expect(mark?.closest('th')).toHaveTextContent(`Daniel Okafor ${marker}`)
    expect(screen.getAllByText(marker)).toHaveLength(1)
  })

  it('keeps the last status on screen, with a warning, when a refresh fails', async () => {
    await i18n.changeLanguage('en')
    const send = vi.fn<typeof fetch>()
    send.mockResolvedValueOnce(json(STATUS))
    send.mockResolvedValue(json({ detail: 'down' }, 503))
    vi.stubGlobal('fetch', send)
    const client = newClient()
    mount(client)
    expect(await screen.findByText('Acme')).toBeInTheDocument()
    await refresh(client)
    expect(await screen.findByText(/Could not refresh the status/)).toBeInTheDocument()
    expect(screen.getByText('Acme')).toBeInTheDocument()
    expect(screen.getByText(/Checked/)).toBeInTheDocument()
  })

  it('hides the last status when the refresh is refused', async () => {
    await i18n.changeLanguage('en')
    const send = vi.fn<typeof fetch>()
    send.mockResolvedValueOnce(json(STATUS))
    send.mockResolvedValue(json({ detail: 'no' }, 403))
    vi.stubGlobal('fetch', send)
    const client = newClient()
    mount(client)
    expect(await screen.findByText('Acme')).toBeInTheDocument()
    await refresh(client)
    await waitFor(() => expect(screen.queryByText('Acme')).toBeNull())
    expect(screen.getByRole('alert')).toBeInTheDocument()
  })

  it('keeps the status hidden after a refusal followed by a transient failure, until one succeeds', async () => {
    await i18n.changeLanguage('en')
    const send = vi.fn<typeof fetch>()
    send.mockResolvedValueOnce(json(STATUS))
    send.mockResolvedValueOnce(json({ detail: 'no' }, 403))
    send.mockResolvedValueOnce(json({ detail: 'down' }, 503))
    send.mockResolvedValue(json(STATUS))
    vi.stubGlobal('fetch', send)
    const client = newClient()
    mount(client)
    expect(await screen.findByText('Acme')).toBeInTheDocument()
    await refresh(client)
    await waitFor(() => expect(screen.queryByText('Acme')).toBeNull())
    await refresh(client)
    expect(screen.queryByText('Acme')).toBeNull()
    await refresh(client)
    expect(await screen.findByText('Acme')).toBeInTheDocument()
  })

  it('keeps the status hidden when the page is left and opened again after the refusal', async () => {
    await i18n.changeLanguage('en')
    const send = vi.fn<typeof fetch>()
    send.mockResolvedValueOnce(json(STATUS))
    send.mockResolvedValueOnce(json({ detail: 'no' }, 403))
    send.mockResolvedValue(json({ detail: 'down' }, 503))
    vi.stubGlobal('fetch', send)
    const client = newClient()
    const view = mount(client)
    expect(await screen.findByText('Acme')).toBeInTheDocument()
    await refresh(client)
    await waitFor(() => expect(screen.queryByText('Acme')).toBeNull())
    await refresh(client)
    view.unmount()
    mount(client)
    await waitFor(() => expect(send.mock.calls.length).toBeGreaterThanOrEqual(4))
    expect(screen.queryByText('Acme')).toBeNull()
    expect(screen.getByRole('alert')).toBeInTheDocument()
  })

  it('shows the error alone when there is no status yet', async () => {
    await i18n.changeLanguage('en')
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValue(json({ detail: 'down' }, 503)))
    mount(newClient())
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.queryByText(/Could not refresh the status/)).toBeNull()
  })

  it('renders the totals of a server that sends no workspace breakdown', async () => {
    await i18n.changeLanguage('en')
    const storage: Record<string, unknown> = { ...STATUS.storage }
    delete storage.workspaces
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValue(json({ ...STATUS, storage })))
    mount(newClient())
    expect(await screen.findByText(/2 files/)).toBeInTheDocument()
    expect(screen.queryByText('Acme')).toBeNull()
  })
})
