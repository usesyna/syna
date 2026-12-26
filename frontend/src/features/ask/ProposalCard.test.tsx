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
    evidence: [],
    rows: [],
    names: {},
    linked: [],
    stops_sharing: false,
    thread: null,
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
    can_undo: false,
    undone: false,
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

  it('says when a change ends the sharing, also when it started since the preview', async () => {
    const line = /no longer open to the people outside the project/
    const ending = { ...preview(), stops_sharing: true }
    const send = stubFetch(
      json(
        {
          code: 'ask.proposal_stale',
          detail: 'This would stop being shared',
          params: { preview: ending, reason: 'sharing' },
        },
        409,
      ),
      json(proposal({ status: 'applied', preview: ending, result: {} })),
    )
    renderCard(proposal())
    expect(card()).not.toHaveTextContent(line)
    fireEvent.click(screen.getByRole('button', { name: /Confirm/ }))
    expect(await screen.findByRole('alert')).toHaveTextContent('It was shared after this')
    expect(card()).toHaveTextContent(line)
    fireEvent.click(screen.getByRole('button', { name: /Confirm/ }))
    await waitFor(() => expect(card()).toHaveTextContent('Done'))
    expect(card()).not.toHaveTextContent(line)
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

  it('shows a long text whole on request', () => {
    const markdown = Array.from({ length: 10 }, (_, index) => `Line ${index + 1}`).join('\n')
    renderCard(proposal({ editable: [], arguments: { project_id: 'p1', markdown } }))
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const text = card().querySelector('pre')!
    expect(text).toHaveTextContent('Line 6')
    expect(text).not.toHaveTextContent('Line 7')
    const more = screen.getByRole('button', { name: 'Show all 10 lines' })
    expect(more).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(more)
    expect(text).toHaveTextContent('Line 10')
    expect(screen.getByRole('button', { name: 'Show less' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })

  it('previews every row added, with all its values and its body', () => {
    renderCard(
      proposal({
        tool: 'create_rows',
        editable: [],
        arguments: {
          database_id: 'd1',
          rows: [
            {
              title: 'Call Ada',
              values: { Status: 'Doing', Due: { start: '2026-12-01', end: '2026-12-03' } },
              body: 'Ask about the contract',
            },
            { title: 'Ship', values: { Owner: null } },
            { title: 'Write notes', body: 'Agenda\nRisks' },
          ],
        },
        preview: {
          ...preview(),
          title: 'Tasks',
          target: { kind: 'database', id: 'd1', title: 'Tasks' },
        },
      }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const rows = within(screen.getByRole('list', { name: '3 rows' })).getAllByRole('listitem')
    expect(rows.map((row) => row.textContent)).toEqual([
      'Call AdaStatusDoingDue2026-12-01 → 2026-12-03Ask about the contract',
      'ShipOwnerempty',
      'Write notesAgenda\nRisks',
    ])
  })

  it('previews every value an edit of a row sets, and its title from what it was', () => {
    renderCard(
      proposal({
        tool: 'update_row',
        editable: ['title'],
        arguments: {
          row_id: 'r1',
          base_version: 3,
          title: 'Ship v2',
          values: { Status: 'Done', Tags: ['launch', 'q4'], Owner: null },
        },
        preview: {
          ...preview(),
          action: 'update',
          title: 'Ship v2',
          target: { kind: 'database_row', id: 'r1', title: 'Ship' },
        },
      }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview and edit' }))
    const row = screen.getByRole('group', { name: /Edit row/ })
    const terms = within(row).getAllByRole('term')
    const details = within(row).getAllByRole('definition')
    expect(terms.map((term) => term.textContent)).toEqual(['Title', 'Status', 'Tags', 'Owner'])
    expect(details.map((detail) => detail.textContent)).toEqual([
      'Ship → Ship v2',
      'Done',
      'launch, q4',
      'empty',
    ])
  })

  it('previews every element drawn on a whiteboard', () => {
    renderCard(
      proposal({
        tool: 'add_whiteboard_elements',
        editable: [],
        arguments: {
          whiteboard_id: 'b1',
          elements: [
            {
              kind: 'rectangle',
              ref: 'login',
              x: 0,
              y: 0,
              width: 200,
              height: 100,
              text: 'Login',
              fill: 'yellow',
            },
            { kind: 'sticky', x: 300, y: 0, text: 'Ask legal', frame: 'flow' },
            { kind: 'arrow', from: 'login', to: { x: 400, y: 50 }, text: 'then' },
            { kind: 'frame', ref: 'flow', text: 'Flow', contains: ['login'] },
          ],
        },
        preview: {
          ...preview(),
          action: 'update',
          title: 'Sketch',
          target: { kind: 'whiteboard', id: 'b1', title: 'Sketch' },
        },
      }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const items = within(screen.getByRole('group', { name: /Add shapes to/ })).getAllByRole(
      'listitem',
    )
    expect(items.map((item) => item.textContent)).toEqual([
      'Rectangle “Login” · named login · (0, 0) · 200 × 100 · fill yellow',
      'Sticky note “Ask legal” · (300, 0) · in the frame flow',
      'Arrow “then” · login → (400, 50)',
      'Frame “Flow” · named flow · around login',
    ])
  })

  it('previews a diagram node by node and connection by connection', () => {
    renderCard(
      proposal({
        tool: 'add_whiteboard_diagram',
        editable: [],
        arguments: {
          whiteboard_id: 'b1',
          nodes: [
            { id: 'a', label: 'Login' },
            { id: 'b', label: 'Dashboard', kind: 'ellipse', color: 'blue' },
          ],
          edges: [{ from: 'a', to: 'b', label: 'success' }],
          direction: 'right',
        },
        preview: {
          ...preview(),
          action: 'update',
          title: 'Sketch',
          target: { kind: 'whiteboard', id: 'b1', title: 'Sketch' },
        },
      }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const row = screen.getByRole('group', { name: /Add a diagram to/ })
    expect(row).toHaveTextContent('2 nodes · 1 connection · laid out left to right')
    const nodes = within(within(row).getByRole('list', { name: 'Nodes' })).getAllByRole('listitem')
    expect(nodes.map((node) => node.textContent)).toEqual([
      'Rectangle “Login”',
      'Ellipse “Dashboard” · fill blue',
    ])
    const edges = within(row).getByRole('list', { name: 'Connections' })
    expect(edges).toHaveTextContent('“Login” → “Dashboard” · success')
  })

  it('says what goes to the trash with a page without counting it', () => {
    renderCard(
      proposal({
        tool: 'trash_page',
        editable: [],
        arguments: { id: 'page-1' },
        preview: {
          ...preview(),
          action: 'trash',
          title: 'Old plans',
          target: { kind: 'page', id: 'page-1', title: 'Old plans' },
          trashed: { rows: [] },
        },
      }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const row = screen.getByRole('group', { name: /Move to the trash/ })
    expect(row).toHaveTextContent('Everything under it goes to the trash with it.')
    expect(row).not.toHaveTextContent(/sub-page/)
  })

  it('names the evidence a fact rests on', () => {
    renderCard(
      proposal({
        tool: 'add_fact',
        editable: ['level', 'title'],
        arguments: { text: 'The freeze starts Monday.', evidence_ids: ['m1', 'm2'] },
        preview: {
          ...preview(),
          title: null,
          evidence: [
            { id: 'm1', name: 'Release calendar' },
            { id: 'm2', name: 'Freeze thread' },
          ],
        },
      }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview and edit' }))
    const evidence = screen.getByRole('list', { name: 'Rests on' })
    expect(
      within(evidence)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual(['Release calendar', 'Freeze thread'])
  })

  it('names the thread a reply goes in', () => {
    renderCard(
      proposal({
        tool: 'post_message',
        editable: [],
        arguments: { conversation_id: 'c9', text: 'Friday.', thread_root_id: 'm7' },
        preview: {
          ...preview(),
          action: 'post',
          title: 'launch',
          target: { kind: 'conversation', id: 'c9', title: 'launch' },
          thread: { id: 'm7', author: 'Ada Lovelace', created_at: '2026-11-02T09:30:00Z' },
        },
      }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(screen.getByRole('group', { name: /Post a message in/ })).toHaveTextContent(
      'As a reply in the thread Ada Lovelace started on',
    )
  })

  it('shows a title cleared by an edit of a row', () => {
    renderCard(
      proposal({
        tool: 'update_row',
        editable: [],
        arguments: { row_id: 'r1', base_version: 1, title: '' },
        preview: {
          ...preview(),
          action: 'update',
          title: 'Ship',
          target: { kind: 'database_row', id: 'r1', title: 'Ship' },
        },
      }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const row = screen.getByRole('group', { name: /Edit row/ })
    expect(within(row).getByRole('definition')).toHaveTextContent('Ship → empty')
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

  it('says that only the asker reads what it remembers about them', () => {
    renderCard(
      proposal({
        tool: 'remember_about_me',
        arguments: { text: 'I am the contact for the B2B customers' },
        preview: {
          ...preview(1),
          title: null,
          project: { id: 'p1', name: 'General' },
          level: { rank: 10, name: 'Internal' },
        },
        editable: [],
      }),
    )
    const row = screen.getByRole('group', { name: /Remember about you/ })
    expect(row).toHaveTextContent('Remember about you: I am the contact for the B2B customers')
    expect(row).toHaveTextContent('in Acme')
    expect(row).toHaveTextContent('only you read it')
    expect(row).not.toHaveTextContent('readable by')
    expect(row).not.toHaveTextContent('Internal')
    fireEvent.click(within(row).getByRole('button', { name: 'Preview' }))
    expect(row).toHaveTextContent('only for your own questions')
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
