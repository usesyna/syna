import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { ThemeProvider } from '@/lib/theme'
import { AcceptInvitePage } from './AcceptInvitePage'

const invite = {
  workspace_id: 'w1',
  workspace_slug: 'acme',
  workspace_name: 'Acme',
  email: 'bob@example.com',
  role: 'editor',
  open_projects: 2,
  all_projects: true,
  invited_by_name: 'Ada',
  expires_at: '2027-01-01T00:00:00Z',
  account_exists: false,
}

function show(changes: object) {
  vi.stubGlobal('fetch', (request: Request) =>
    Promise.resolve(
      new URL(request.url).pathname.includes('/invites/')
        ? Response.json({ ...invite, ...changes })
        : Response.json({ detail: 'Not authenticated', code: 'auth.required' }, { status: 401 }),
    ),
  )
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <ThemeProvider>
        <MemoryRouter initialEntries={['/invite/token']}>
          <Routes>
            <Route path="/invite/:token" element={<AcceptInvitePage />} />
          </Routes>
        </MemoryRouter>
      </ThemeProvider>
    </QueryClientProvider>,
  )
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('says what the person will open, each project with the role they have there', async () => {
  show({
    projects: [
      { id: '1', name: 'Studio', role: null },
      { id: '2', name: 'Contracts', role: 'viewer' },
      { id: '3', name: 'Events', role: 'admin' },
    ],
  })
  expect(
    await screen.findByText(
      'You will read and write in 3 projects. They include Studio. ' +
        'You will manage Events. You will only read Contracts.',
    ),
  ).toBeInTheDocument()
})

it('gives an admin every project, whatever role the invitation names', async () => {
  show({
    role: 'admin',
    open_projects: 4,
    projects: [{ id: '2', name: 'Contracts', role: 'viewer' }],
  })
  expect(
    await screen.findByText(
      'You will manage the workspace and its 5 projects. They include Contracts.',
    ),
  ).toBeInTheDocument()
})

it('says when an invitation opens only some projects', async () => {
  show({
    open_projects: 0,
    all_projects: false,
    projects: [
      { id: '1', name: 'Studio', role: null },
      { id: '2', name: 'Contracts', role: null },
    ],
  })
  expect(await screen.findByText(/see only Studio and Contracts/)).toBeInTheDocument()
})

it('says each role once when only some projects open', async () => {
  show({
    open_projects: 0,
    all_projects: false,
    projects: [
      { id: '1', name: 'Studio', role: null },
      { id: '2', name: 'Contracts', role: 'viewer' },
    ],
  })
  expect(
    await screen.findByText(
      'You will read and write in Studio. You will only read Contracts. ' +
        "You won't see any other project.",
    ),
  ).toBeInTheDocument()
})
