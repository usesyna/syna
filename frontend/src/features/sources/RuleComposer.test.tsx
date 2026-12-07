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
import type { RuleSeed } from './ruleClauses'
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

const SEED: RuleSeed = {
  key: 'item:w1',
  conditions: { fields: { repository: ['infra-terraform'] } },
  workspaceId: 'acme',
  projectId: 'infra',
  // The lowest level the item it is made from may be filed at.
  levelRank: 20,
}

async function setup(seed: RuleSeed | null = SEED) {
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
              <RuleComposer connection={connection} seed={seed ?? undefined} />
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

async function sent(fetch: ReturnType<typeof vi.fn<(request: Request) => Promise<Response>>>) {
  await waitFor(() =>
    expect(fetch.mock.calls.some(([call]) => call.url.endsWith('/routing-rules'))).toBe(true),
  )
  const request = fetch.mock.calls
    .map(([call]) => call)
    .find((call) => call.url.endsWith('/routing-rules'))!
  return request.json()
}

it('reads as a sentence: a condition per line, then where it files', async () => {
  await setup()
  expect(screen.getByRole('combobox', { name: 'If' })).toHaveValue('field')
  expect(screen.getByRole('textbox', { name: 'Field' })).toHaveValue('repository')
  expect(screen.getByRole('button', { name: 'Remove infra-terraform' })).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'is' })).toHaveAccessibleDescription(
    'Separate values with commas; * stands for any text.',
  )
  expect(screen.getByText('Then')).toBeInTheDocument()
  expect(screen.getByRole('combobox', { name: 'Workspace' })).toHaveValue('acme')
  expect(screen.getByRole('combobox', { name: 'Project' })).toHaveValue('infra')
})

it('adds and removes conditions, and says when none is left', async () => {
  const { user } = await setup(null)
  expect(screen.getByRole('combobox', { name: 'If' })).toHaveValue('labels')
  await user.click(screen.getByRole('button', { name: 'Add a condition' }))
  // The next condition tests what the first does not.
  expect(screen.getByRole('combobox', { name: 'And if' })).toHaveValue('field')
  const [first] = screen.getAllByRole('button', { name: 'Remove condition' })
  await user.click(first!)
  expect(screen.getByRole('combobox', { name: 'If' })).toHaveValue('field')
  await user.click(screen.getByRole('button', { name: 'Remove condition' }))
  expect(screen.getByText('No condition: it takes everything that reaches it.')).toBeVisible()
})

it('turns typed values into chips and sends them as the same list', async () => {
  const { user, fetch } = await setup(null)
  const values = screen.getByRole('textbox', { name: 'is' })
  await user.type(values, 'urgent{Enter}ops-*,')
  expect(values).toHaveValue('')
  expect(screen.getByRole('button', { name: 'Remove urgent' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Remove ops-*' })).toBeInTheDocument()
  // Backspace on the empty field takes the last chip away.
  await user.type(values, '{Backspace}')
  expect(screen.queryByRole('button', { name: 'Remove ops-*' })).not.toBeInTheDocument()
  // A pasted list splits on its commas; what is still typed counts too.
  await user.click(values)
  await user.paste('infra, ops')
  expect(screen.getByRole('button', { name: 'Remove infra' })).toBeInTheDocument()
  expect(values).toHaveValue(' ops')
  await user.click(screen.getByRole('button', { name: 'Remove urgent' }))

  await user.click(screen.getByRole('button', { name: 'Add rule' }))
  expect(await sent(fetch)).toMatchObject({
    conditions: { labels: ['infra', 'ops'] },
    project_id: 'general',
    at_least_project_level: true,
  })
  // The form starts again, chips and all.
  await waitFor(() => expect(screen.queryByRole('button', { name: /^Remove infra/ })).toBeNull())
})
