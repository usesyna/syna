import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import type { MemoryDetail as Detail } from './api'
import { MemoryDetail } from './MemoryDetail'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

const mirror = {
  id: 'mirror',
  kind: 'page',
  external_id: 'page-1',
  source_type: 'page',
  item_type: 'page',
  title: 'Heron digest',
  body: 'Heron count in the west marsh is forty.',
  body_format: 'text',
  excerpt: 'Heron count in the west marsh is forty.',
  summary: null,
  url: null,
  workspace_id: 'workspace',
  project_id: 'project',
  level_rank: 0,
  audience_id: null,
  labels: [],
  label_origins: {},
  metadata: {},
  evidence: [],
  facts: [],
  evidence_changed: false,
  evidence_lost: false,
  origin: null,
  review_status: null,
  review_revision: null,
  verified: false,
  verified_by_id: null,
  verified_at: null,
  parent: null,
  parent_id: null,
  author: null,
  connection_id: null,
  occurred_at: '2026-12-01T10:00:00Z',
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-01T10:00:00Z',
  source_created_at: null,
  source_updated_at: null,
  trashed_at: null,
  purge_at: null,
  provenance: { client_name: null, token_id: null, user_id: null },
  can: {
    change_level: false,
    edit: false,
    purge: false,
    restore: false,
    trash: false,
    verify: false,
  },
} as unknown as Detail

it('warns that a page opened from the memory may be outdated', async () => {
  const requested: string[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    requested.push(url.pathname)
    if (url.pathname === '/api/v1/memory/items/mirror') return Response.json(mirror)
    if (url.pathname === '/api/v1/pages/page-1/summary') {
      return Response.json({
        item_id: 'mirror',
        needs_redo: true,
        possibly_stale: true,
        derived_from: [],
        redo_note: 'Count again after the storm.',
        redo_requested_by_agent: true,
        redo_requested_at: '2026-12-02T10:00:00Z',
        revision: 'r1',
      })
    }
    return Response.json([])
  })
  const workspace = { id: 'workspace', slug: 'acme', kind: 'company' } as Workspace
  render(
    <MemoryRouter>
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <ShellPageContext.Provider
          value={{
            workspace,
            setTitle: () => {},
            topBarSlots: { level: null, presence: null, actions: null },
          }}
        >
          <TooltipProvider>
            <MemoryDetail itemId="mirror" variant="page" hrefFor={() => '/'} />
          </TooltipProvider>
        </ShellPageContext.Provider>
      </QueryClientProvider>
    </MemoryRouter>,
  )

  expect(await screen.findByText('Count again after the storm.')).toBeVisible()
  expect(screen.getByText(/An agent asked for it to be redone/)).toBeVisible()
  expect(screen.getByText('A source changed after it was written.')).toBeVisible()
  expect(requested).not.toContain('/api/v1/memory/items/mirror/summary')
})

it('opens Ask for a redo of a fact in its note, and gives the focus back to the menu', async () => {
  const fact = { ...mirror, id: 'fact', kind: 'fact', external_id: null, source_type: null }
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname === '/api/v1/memory/items/fact') return Response.json(fact)
    if (url.pathname === '/api/v1/workspaces/workspace/projects') {
      return Response.json([{ id: 'project', slug: 'ops', name: 'Operations', role: 'admin' }])
    }
    return Response.json({ detail: 'not stubbed' }, { status: 404 })
  })
  const workspace = { id: 'workspace', slug: 'acme', kind: 'company' } as Workspace
  const user = userEvent.setup()
  render(
    <MemoryRouter>
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <ShellPageContext.Provider
          value={{
            workspace,
            setTitle: () => {},
            topBarSlots: { level: null, presence: null, actions: null },
          }}
        >
          <TooltipProvider>
            <MemoryDetail itemId="fact" variant="page" hrefFor={() => '/'} />
          </TooltipProvider>
        </ShellPageContext.Provider>
      </QueryClientProvider>
    </MemoryRouter>,
  )

  const trigger = await screen.findByRole('button', { name: 'More actions' })
  trigger.focus()
  await user.keyboard('{Enter}')
  ;(await screen.findByRole('menuitem', { name: 'Ask for a redo' })).focus()
  await user.keyboard('{Enter}')
  const dialog = await screen.findByRole('dialog', { name: 'Ask for a redo' })
  await waitFor(() => expect(screen.getByLabelText(/What needs to change/)).toHaveFocus())
  // The closing menu does not take the focus back once the dialog is open.
  await new Promise((resolve) => setTimeout(resolve, 50))
  expect(screen.getByLabelText(/What needs to change/)).toHaveFocus()
  await user.keyboard('{Escape}')
  await waitFor(() => expect(dialog).not.toBeInTheDocument())
  await waitFor(() => expect(trigger).toHaveFocus())
})
