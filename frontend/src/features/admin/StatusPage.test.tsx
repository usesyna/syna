import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import i18n from '@/i18n'
import { StatusPage } from './StatusPage'
import type { InstanceStatus } from './status'

vi.mock('./AdminPage', () => ({
  AdminPage: ({ children }: { children: ReactNode }) => <>{children}</>,
}))

const query = vi.hoisted(() => ({ current: {} as Record<string, unknown> }))
vi.mock('./api', () => ({
  adminKeys: { status: ['status'] },
  useInstanceStatus: () => query.current,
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
        attachments: 2,
        bytes: 2048,
        trashed_bytes: 0,
      },
    ],
    disk_free_bytes: 50,
    disk_total_bytes: 100,
  },
  sections: {},
}

function show(overrides: Record<string, unknown>) {
  query.current = {
    isPending: false,
    isError: false,
    isFetching: false,
    error: null,
    data: STATUS,
    dataUpdatedAt: Date.parse('2026-11-30T10:00:00Z'),
    refetch: vi.fn(),
    ...overrides,
  }
  return render(<StatusPage />)
}

describe('StatusPage', () => {
  it('keeps the last status on screen, with a warning, when a refresh fails', async () => {
    await i18n.changeLanguage('en')
    show({ isError: true, error: new ApiError(503) })
    expect(screen.getByText(/Could not refresh the status/)).toBeInTheDocument()
    expect(screen.getByText('Acme')).toBeInTheDocument()
    expect(screen.getByText(/Checked/)).toBeInTheDocument()
  })

  it('hides the last status when the refresh is refused', async () => {
    await i18n.changeLanguage('en')
    show({ isError: true, error: new ApiError(403) })
    expect(screen.queryByText('Acme')).toBeNull()
    expect(screen.getByRole('alert')).toBeInTheDocument()
  })

  it('keeps the status hidden after a refusal followed by a transient failure', async () => {
    await i18n.changeLanguage('en')
    const view = show({ isError: true, error: new ApiError(403) })
    query.current = { ...query.current, error: new ApiError(503) }
    view.rerender(<StatusPage />)
    expect(screen.queryByText('Acme')).toBeNull()
    query.current = { ...query.current, isError: false, error: null }
    view.rerender(<StatusPage />)
    expect(screen.getByText('Acme')).toBeInTheDocument()
  })

  it('shows the error alone when there is no status yet', async () => {
    await i18n.changeLanguage('en')
    show({ isError: true, error: new ApiError(503), data: undefined })
    expect(screen.queryByText(/Could not refresh the status/)).toBeNull()
    expect(screen.getByRole('alert')).toBeInTheDocument()
  })

  it('renders the totals of a server that sends no workspace breakdown', async () => {
    await i18n.changeLanguage('en')
    const storage: Record<string, unknown> = { ...STATUS.storage }
    delete storage.workspaces
    show({ data: { ...STATUS, storage } })
    expect(screen.queryByText('Acme')).toBeNull()
    expect(screen.getByText(/2 files/)).toBeInTheDocument()
  })
})
