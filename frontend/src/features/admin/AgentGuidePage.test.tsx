import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { AgentGuidePage } from './AgentGuidePage'

vi.mock('./AdminPage', () => ({
  AdminPage: ({ children }: { children: ReactNode }) => <>{children}</>,
}))
// The guide of the server is covered by AgentGuideSection.test.
vi.mock('@/features/settings/AgentGuideSection', () => ({
  AgentGuideSection: () => <p>guide of the server</p>,
}))

function serve(projects: unknown[]) {
  const send = vi
    .fn<typeof fetch>()
    .mockResolvedValue(
      new Response(JSON.stringify(projects), { headers: { 'Content-Type': 'application/json' } }),
    )
  vi.stubGlobal('fetch', send)
  return send
}

function show() {
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient()}>
        <AgentGuidePage />
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

describe('AgentGuidePage', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('leads from the guide of the server to the projects with a guide of their own', async () => {
    const send = serve([
      {
        project_id: 'p1',
        project_name: 'Kitchen',
        project_slug: 'kitchen',
        workspace_id: 'w1',
        workspace_name: 'Home',
        workspace_slug: 'home',
        length: 1234,
        edited_at: null,
      },
      ...['Home', 'Studio'].map((workspace) => ({
        project_id: `general-${workspace}`,
        project_name: 'General',
        project_slug: 'general',
        workspace_id: workspace,
        workspace_name: workspace,
        workspace_slug: workspace.toLowerCase(),
        length: 10,
        edited_at: '2026-12-07T10:00:00Z',
      })),
    ])
    show()
    expect(screen.getByText('guide of the server')).toBeInTheDocument()
    const link = await screen.findByRole('link', { name: 'Open the guide of Kitchen in Home' })
    expect(link).toHaveAttribute('href', '/settings/w/home/p/kitchen#agent-guide')
    expect(link).toHaveTextContent('Home · 1,234 characters')
    // Two projects of the same name are told apart by their workspace.
    expect(
      screen.getByRole('link', { name: 'Open the guide of General in Studio' }),
    ).toHaveAttribute('href', '/settings/w/studio/p/general#agent-guide')
    expect(
      screen.getByRole('link', { name: 'Open the guide of General in Home' }),
    ).toBeInTheDocument()
    expect((send.mock.calls[0]![0] as Request).url).toContain(
      '/api/v1/instance/agent-guide/projects',
    )
  })

  it('says when no project has a guide of its own', async () => {
    serve([])
    show()
    expect(
      await screen.findByText('No project you can open has its own guide yet.'),
    ).toBeInTheDocument()
  })

  it('reads in Italian', async () => {
    await i18n.changeLanguage('it')
    serve([])
    show()
    expect(await screen.findByText('Progetti con una guida propria')).toBeInTheDocument()
  })
})
