import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import type { Settings } from '../api'
import { BriefingSection } from './BriefingSection'

vi.mock('@/api/hooks', async (original) => ({
  ...(await original<typeof import('@/api/hooks')>()),
  useWorkspaces: () => [{ id: 'w1', kind: 'company', name: 'Acme' }],
  useProjects: () => ({
    isPending: false,
    isError: false,
    data: [
      { id: 'p1', name: 'Launch' },
      { id: 'p2', name: 'Support' },
    ],
  }),
}))
vi.mock('@/features/shell/WorkspaceContext', () => ({
  useCurrentWorkspace: () => ({ id: 'w1', kind: 'company', name: 'Acme' }),
}))

afterEach(() => vi.unstubAllGlobals())

it('turns the briefing off and leaves a project out of it', async () => {
  await i18n.changeLanguage('en')
  const sent: unknown[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    const body = await request.json()
    sent.push(body)
    return Response.json({ ...settings, ...body })
  })
  const settings = {
    briefing_enabled: true,
    briefing_hidden_projects: ['p2'],
  } as Settings
  const client = new QueryClient()
  const { rerender } = render(
    <QueryClientProvider client={client}>
      <BriefingSection settings={settings} />
    </QueryClientProvider>,
  )
  expect(screen.getByRole('switch', { name: 'Launch' })).toBeChecked()
  expect(screen.getByRole('switch', { name: 'Support' })).not.toBeChecked()

  fireEvent.click(screen.getByRole('switch', { name: 'Launch' }))
  await waitFor(() => expect(sent).toEqual([{ briefing_hidden_projects: ['p2', 'p1'] }]))

  fireEvent.click(screen.getByRole('switch', { name: 'Show the briefing on Home' }))
  await waitFor(() => expect(sent).toHaveLength(2))
  expect(sent[1]).toEqual({ briefing_enabled: false })
  rerender(
    <QueryClientProvider client={client}>
      <BriefingSection settings={{ ...settings, briefing_enabled: false }} />
    </QueryClientProvider>,
  )
  expect(screen.getByRole('switch', { name: 'Support' })).toBeDisabled()
})
