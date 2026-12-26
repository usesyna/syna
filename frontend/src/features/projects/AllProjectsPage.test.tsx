import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { AllProjectsPage } from './AllProjectsPage'

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

const spaces = ['north', 'south'].map(
  (id) =>
    ({ id, slug: id, name: id, kind: 'company', role: 'viewer', role_needed: {} }) as Workspace,
)

function mount(directory: () => Response | Promise<Response>, all = false) {
  vi.stubGlobal('fetch', async () => directory())
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada', name: 'Ada' }, workspaces: spaces })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ShellPageContext.Provider
          value={{
            workspace: spaces[0]!,
            allWorkspaces: all,
            setTitle: () => {},
            topBarSlots: { actions: null, level: null, presence: null },
          }}
        >
          <Toaster>
            <AllProjectsPage />
          </Toaster>
        </ShellPageContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const browsed = (workspace: string) => localStorage.getItem(`syna.setup-browsed.ada.${workspace}`)

it('credits browsing only once the directory has loaded', async () => {
  await i18n.changeLanguage('en')
  mount(() => Response.json({}, { status: 500 }))
  await screen.findByRole('alert')
  expect(browsed('north')).toBeNull()
})

it('credits the workspaces the directory listed, once it has loaded', async () => {
  await i18n.changeLanguage('en')
  mount(() => Response.json([]), true)
  await waitFor(() => expect(browsed('north')).toBe('yes'))
  expect(browsed('south')).toBe('yes')
})

it('credits only the workspace the filter picked', async () => {
  await i18n.changeLanguage('en')
  let calls = 0
  mount(() => (calls++ === 0 ? new Promise<Response>(() => {}) : Response.json([])), true)
  fireEvent.change(await screen.findByLabelText('Filter by workspace'), {
    target: { value: 'south' },
  })
  await waitFor(() => expect(browsed('south')).toBe('yes'))
  expect(browsed('north')).toBeNull()
})
