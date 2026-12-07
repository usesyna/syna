import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import type { UnroutedItem } from './api'
import { UnroutedSection } from './Routing'

const filed = vi.hoisted(() => vi.fn())
vi.mock('./api', async (original) => ({
  ...(await original<typeof import('./api')>()),
  fileUnrouted: filed,
}))

vi.mock('@/api/hooks', async (original) => ({
  ...(await original<typeof import('@/api/hooks')>()),
  useWorkspaces: () => [{ id: 'acme', name: 'Acme' }],
  useLevels: () => ({ data: [{ rank: 10, name: 'Internal', color: '#2563eb' }] }),
  useProjects: () => ({
    data: [
      { id: 'general', name: 'General', role: 'admin', default_level_rank: 10 },
      { id: 'eng', name: 'Engineering', role: 'admin', default_level_rank: 10 },
    ],
  }),
}))

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

const waiting = (id: string, suggested: boolean) =>
  ({
    id,
    title: id,
    workspace_id: 'acme',
    connection_id: 'hooks',
    connection_name: 'Company webhooks',
    fields: { team: 'platform' },
    awaiting_parent: false,
    restricted: false,
    rule_id: null,
    suggestion: suggested
      ? {
          workspace_id: 'acme',
          project_id: 'eng',
          level_rank: 20,
          count: 1,
          field: 'team',
          value: 'platform',
        }
      : null,
  }) as unknown as UnroutedItem

function show(items: UnroutedItem[]) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <UnroutedSection items={items} lead="Lead" />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

it('says once why items like these have no suggestion', () => {
  show([waiting('a', false), waiting('b', false), waiting('c', false)])
  expect(screen.getAllByText(/No suggestion/)).toHaveLength(1)
})

it('explains on the first row that shows a note, past a restricted item', () => {
  show([{ ...waiting('hidden', false), restricted: true } as UnroutedItem, waiting('b', false)])
  expect(screen.getAllByText(/No suggestion/)).toHaveLength(1)
})

it('starts the project menu on the suggested project', () => {
  show([waiting('a', true)])
  expect(screen.getByRole('combobox', { name: 'Project to sort it into' })).toHaveValue('eng')
})

it('files in the suggested project at the suggested level from the menu too', async () => {
  filed.mockResolvedValue({})
  show([waiting('a', true)])
  fireEvent.click(screen.getByRole('button', { name: 'Sort' }))
  await waitFor(() => expect(filed).toHaveBeenCalledWith('a', 'eng', 20, true))
})

it('offers one button to sort an item where the menu already suggests', () => {
  show([waiting('a', true)])
  expect(screen.getByRole('button', { name: 'Sort' })).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Sort it there' })).toBeNull()
})

it('keeps the button of the suggestion when the menu cannot list its project', async () => {
  filed.mockResolvedValue({})
  const elsewhere = waiting('a', true)
  show([{ ...elsewhere, suggestion: { ...elsewhere.suggestion!, project_id: 'ops' } }])
  fireEvent.click(screen.getByRole('button', { name: 'Sort it there' }))
  await waitFor(() => expect(filed).toHaveBeenCalledWith('a', 'ops', 20, true))
})

it('names the field of the source in the language of the interface', async () => {
  show([{ ...waiting('a', false), fields: { sender: 'ops@acme.test' } } as UnroutedItem])
  expect(
    screen.getByText('No suggestion: nothing from this sender has been sorted yet.'),
  ).toBeVisible()
  cleanup()
  await i18n.changeLanguage('it')
  show([{ ...waiting('a', false), fields: { mailbox: 'support' } } as UnroutedItem])
  expect(
    screen.getByText(
      'Nessun suggerimento: da questa casella di posta non è ancora stato smistato niente.',
    ),
  ).toBeVisible()
})
