import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router'
import { queryKeys } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import type { Connection } from './api'
import { RuleComposer } from './Routing'

afterEach(() => vi.unstubAllGlobals())

const acme = {
  id: 'acme',
  slug: 'acme',
  name: 'Acme',
  kind: 'company',
  role: 'admin',
  clearance_rank: 20,
} as Workspace
const connection = {
  id: 'github',
  scope: 'shared',
  workspace_id: 'acme',
  private: false,
} as Connection

async function setup() {
  await i18n.changeLanguage('en')
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, { user: { id: 'ada', name: 'Ada' }, workspaces: [acme] })
  client.setQueryData(queryKeys.projects('acme'), [
    { id: 'general', name: 'General', role: 'admin', default_level_rank: 10 },
    { id: 'infra', name: 'Infrastructure', role: 'admin', default_level_rank: 10 },
  ])
  client.setQueryData(queryKeys.levels('acme'), [
    { rank: 10, name: 'Internal' },
    { rank: 20, name: 'Restricted' },
  ])
  const fetch = vi.fn<(request: Request) => Promise<Response>>(async (request) =>
    Response.json(
      request.url.endsWith('/preview')
        ? { checked: 0, matched: 0, taken_first: 0, examples: [] }
        : { state: 'active' },
    ),
  )
  vi.stubGlobal('fetch', fetch)
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ShellPageContext.Provider
          value={{
            workspace: acme,
            setTitle: () => {},
            topBarSlots: { actions: null, level: null, presence: null },
          }}
        >
          <TooltipProvider>
            <Toaster>
              <RuleComposer
                connection={connection}
                seed={{
                  key: 'item:w1',
                  conditions: { fields: { repository: ['infra-terraform'] } },
                  workspaceId: 'acme',
                  projectId: 'infra',
                  // The lowest level the item it is made from may be filed at.
                  levelRank: 20,
                }}
              />
            </Toaster>
          </TooltipProvider>
        </ShellPageContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { user: userEvent.setup(), fetch }
}

it('keeps the level of the item a rule is made from when its destination changes', async () => {
  const { user, fetch } = await setup()
  const level = screen.getByRole('combobox', { name: 'Level' })
  expect(level).toHaveValue('20')

  await user.selectOptions(screen.getByRole('combobox', { name: 'Project' }), 'general')

  expect(level).toHaveValue('20')
  await user.click(screen.getByRole('button', { name: 'Add rule' }))
  await waitFor(() =>
    expect(fetch.mock.calls.some(([call]) => call.url.endsWith('/routing-rules'))).toBe(true),
  )
  const request = fetch.mock.calls
    .map(([call]) => call)
    .find((call) => call.url.endsWith('/routing-rules'))!
  expect(await request.json()).toMatchObject({
    project_id: 'general',
    level_rank: 20,
    at_least_project_level: true,
  })
})
