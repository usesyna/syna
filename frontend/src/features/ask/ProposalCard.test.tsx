import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import type { ShellPageValue } from '@/features/shell/WorkspaceContext'
import { askKeys } from './api'
import type { AskProposal, AskTurn, ConversationDetail, ProposalPreview } from './api'
import { ProposalCard } from './ProposalCard'

const LEVELS = [
  { rank: 0, name: 'Public', color: '#16a34a' },
  { rank: 10, name: 'Internal', color: '#2563eb' },
  { rank: 20, name: 'Restricted', color: '#d97706' },
  { rank: 30, name: 'Confidential', color: '#dc2626' },
]

vi.mock('@/api/hooks', async (original) => ({
  ...(await original<typeof import('@/api/hooks')>()),
  useLevels: () => ({ data: LEVELS }),
  useProjects: () => ({
    data: [
      { id: 'p1', name: 'Atlas Platform', role: 'editor' },
      { id: 'p2', name: 'Releases', role: 'editor' },
      { id: 'p3', name: 'Board', role: 'viewer' },
    ],
  }),
}))

const workspace = { id: 'w1', slug: 'acme', role: 'editor', kind: 'company' } as Workspace

function preview(readers = 14): ProposalPreview {
  return {
    action: 'create',
    title: 'Atlas 4.2 freeze: open blockers',
    workspace: { id: 'w1', name: 'Acme' },
    project: { id: 'p1', name: 'Atlas Platform' },
    parent: null,
    target: null,
    level: { rank: 20, name: 'Restricted' },
    readers: { total: readers, by_role: [], by_clearance: [] },
    current_markdown: null,
    base_version: null,
    trashed: null,
  }
}

function proposal(change: Partial<AskProposal> = {}): AskProposal {
  return {
    id: 'pr1',
    conversation_id: 'c1',
    turn_id: 't1',
    tool: 'create_page',
    status: 'pending',
    restricted: false,
    arguments: {
      project_id: 'p1',
      title: 'Atlas 4.2 freeze: open blockers',
      markdown: '# Blockers\n\n- AUTH-412 token refresh\n- Webhook retries',
      level_rank: 20,
    },
    preview: preview(),
    editable: ['project', 'level', 'title'],
    level_floor: 20,
    result: null,
    expires_at: new Date(Date.now() + 3_600_000).toISOString(),
    decided_at: null,
    created_at: new Date().toISOString(),
    ...change,
  }
}

/** The card as the thread shows it: read from the cached conversation, which mutations update. */
function Cached() {
  const detail = useQuery<ConversationDetail>({
    queryKey: askKeys.conversation('c1'),
    queryFn: () => new Promise(() => {}),
    enabled: false,
  }).data
  const shown = detail?.turns[0]?.proposals[0]
  return shown ? <ProposalCard proposal={shown} /> : null
}

function renderCard(value: AskProposal) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData<ConversationDetail>(askKeys.conversation('c1'), {
    id: 'c1',
    title: 'Release',
    workspace_id: 'w1',
    project_id: 'p1',
    created_at: '',
    updated_at: '',
    turns: [{ id: 't1', proposals: [value] } as unknown as AskTurn],
  })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <TooltipProvider>
          <ShellPageContext.Provider value={{ workspace } as ShellPageValue}>
            <Cached />
          </ShellPageContext.Provider>
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function stubFetch(...responses: Response[]) {
  const send = vi.fn<typeof fetch>()
  for (const response of responses) send.mockResolvedValueOnce(response)
  vi.stubGlobal('fetch', send)
  return send
}

async function bodyOf(send: ReturnType<typeof stubFetch>, call: number) {
  const request = send.mock.calls[call]![0] as Request
  return { url: request.url, body: await request.text() }
}

const card = () => screen.getByRole('group', { name: /Create page/ })

describe('ProposalCard', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('says what, where, at which level and for how many readers', () => {
    renderCard(proposal())
    const row = card()
    expect(row).toHaveTextContent('Create page Atlas 4.2 freeze: open blockers')
    expect(row).toHaveTextContent('in Atlas Platform')
    expect(row).toHaveTextContent('readable by 14 people')
    expect(row).toHaveTextContent('Restricted')
    expect(within(row).getByRole('button', { name: /Confirm/ })).toBeEnabled()
    expect(within(row).getByRole('button', { name: 'Discard' })).toBeEnabled()
  })

  it('confirms, says it is applying, then links to what was written', async () => {
    const send = stubFetch(
      json(
        proposal({
          status: 'applied',
          result: { id: 'page-9', uri: 'syna://page/0d0d1c4e-6a52-4c8e-9f8b-0b8c3b5b8a11' },
        }),
      ),
    )
    renderCard(proposal())
    fireEvent.click(screen.getByRole('button', { name: /Confirm/ }))
    expect(
      await screen.findByText('Applying…', { selector: '[role="status"]' }),
    ).toBeInTheDocument()
    const open = await screen.findByRole('link', { name: 'Open' })
    expect(open).toHaveAttribute('href', '/pages/0d0d1c4e-6a52-4c8e-9f8b-0b8c3b5b8a11')
    expect(card()).toHaveTextContent('Done')
    expect(screen.queryByRole('button', { name: /Confirm/ })).not.toBeInTheDocument()
    const { url, body } = await bodyOf(send, 0)
    expect(url).toContain('/ask/conversations/c1/proposals/pr1/apply')
    expect(JSON.parse(body)).toEqual({ edits: null })
  })

  it('shows the fresh preview when more people would read it, then confirms again', async () => {
    const send = stubFetch(
      json(
        {
          code: 'ask.proposal_stale',
          detail: 'More people would read this than the preview showed',
          params: { preview: preview(31) },
        },
        409,
      ),
      json(proposal({ status: 'applied', preview: preview(31), result: {} })),
    )
    renderCard(proposal())
    fireEvent.click(screen.getByRole('button', { name: /Confirm/ }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('More people would read this now.')
    expect(alert).toHaveTextContent('31 people will read it')
    expect(card()).toHaveTextContent('readable by 31 people')
    // Still waiting: nothing was written.
    fireEvent.click(screen.getByRole('button', { name: /Confirm/ }))
    await waitFor(() => expect(card()).toHaveTextContent('Done'))
    expect(send).toHaveBeenCalledTimes(2)
  })

  it('never offers a level below the floor, and sends only what changed', async () => {
    const send = stubFetch(json(proposal({ status: 'applied', result: {} })))
    renderCard(proposal())
    fireEvent.click(screen.getByRole('button', { name: 'Preview and edit' }))
    const level = screen.getByRole('combobox', { name: 'Level' })
    expect(
      within(level)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['Restricted', 'Confidential'])
    // A project the person only reads is not offered.
    const project = screen.getByRole('combobox', { name: 'Project' })
    expect(
      within(project)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['Atlas Platform', 'Releases'])
    fireEvent.change(level, { target: { value: '30' } })
    fireEvent.change(screen.getByRole('textbox', { name: 'Title' }), {
      target: { value: 'Freeze blockers' },
    })
    // ⌘↵ from inside the row confirms.
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Title' }), {
      key: 'Enter',
      metaKey: true,
    })
    await waitFor(() => expect(send).toHaveBeenCalledTimes(1))
    const { body } = await bodyOf(send, 0)
    expect(JSON.parse(body)).toEqual({ edits: { title: 'Freeze blockers', level_rank: 30 } })
  })

  it('previews an edit of a page as a line diff', () => {
    renderCard(
      proposal({
        tool: 'update_page',
        editable: ['title'],
        arguments: { id: 'page-1', markdown: 'Freeze on Monday\nTwo blockers', mode: 'replace' },
        preview: {
          ...preview(),
          action: 'update',
          current_markdown: 'Freeze on Monday\nThree blockers',
        },
      }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview and edit' }))
    const diff = screen.getByRole('table', { name: 'Changes to the page' })
    const rows = within(diff)
      .getAllByRole('row')
      .map((row) => row.textContent)
    expect(rows).toEqual([' Freeze on Monday', '−Removed: Three blockers', '+Added: Two blockers'])
  })

  it('records a proposal that changed since as outdated, with nothing written', async () => {
    stubFetch(
      json(
        { code: 'ask.proposal_outdated', detail: 'Changed', params: { reason: 'sources' } },
        409,
      ),
    )
    renderCard(proposal())
    fireEvent.click(screen.getByRole('button', { name: /Confirm/ }))
    await waitFor(() => expect(card()).toHaveTextContent('Outdated'))
    expect(card()).toHaveTextContent('nothing was written')
    expect(screen.queryByRole('button', { name: /Confirm/ })).not.toBeInTheDocument()
  })

  it('discards, and then reads as discarded', async () => {
    stubFetch(json(proposal({ status: 'discarded' })))
    renderCard(proposal())
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }))
    await waitFor(() => expect(card()).toHaveTextContent('Discarded'))
  })

  it('reads as expired once past its expiry, without buttons', () => {
    renderCard(proposal({ expires_at: new Date(Date.now() - 1000).toISOString() }))
    expect(card()).toHaveTextContent('Expired')
    expect(screen.queryByRole('button', { name: 'Discard' })).not.toBeInTheDocument()
  })

  it('shows only its status when the asker no longer reads what it touches', () => {
    renderCard(proposal({ restricted: true, preview: null, arguments: null, status: 'applied' }))
    const row = screen.getByRole('group', { name: 'Proposed change' })
    expect(row).toHaveTextContent('A proposed change you can no longer see')
    expect(row).toHaveTextContent('Done')
    expect(row).not.toHaveTextContent('Atlas')
  })

  it('cannot be decided while its answer is still written', () => {
    const client = new QueryClient()
    act(() => {
      render(
        <QueryClientProvider client={client}>
          <MemoryRouter>
            <ShellPageContext.Provider value={{ workspace } as ShellPageValue}>
              <ProposalCard proposal={proposal()} locked />
            </ShellPageContext.Provider>
          </MemoryRouter>
        </QueryClientProvider>,
      )
    })
    expect(screen.getByRole('button', { name: /Confirm/ })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Discard' })).toBeDisabled()
  })
})
