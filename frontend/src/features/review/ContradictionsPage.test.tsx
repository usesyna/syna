import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { ContradictionsPage } from './ContradictionsPage'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function fact(id: string, body: string, revision: string) {
  return {
    item: {
      id,
      project_id: 'project',
      kind: 'fact',
      source_type: 'manual',
      title: null,
      level_rank: 10,
      review_status: 'approved',
      review_revision: revision,
      created_at: '2026-11-20T10:00:00Z',
      author: { name: 'Giulia Bianchi', user_id: null, external_id: null },
    },
    body,
    evidence: [],
    dated_at: null as string | null,
    revision,
    passage: null as string | null,
    page_id: null as string | null,
    whiteboard_id: null,
  }
}

const pair = {
  id: 'pair',
  workspace_id: 'workspace',
  project_id: 'project',
  relation: 'contradict',
  reason: 'The payment terms differ.',
  status: 'open',
  level_rank: 10,
  facts: [
    fact('thirty', 'Farmacie Riunite pays at 30 days.', 'r30'),
    fact('sixty', 'Farmacie Riunite pays at 60 days.', 'r60'),
  ],
  created_at: '2026-11-20T10:00:00Z',
  resolution: null,
  winner_id: null,
  effective_on: null,
  first_context: null,
  second_context: null,
  merged_id: null,
  decided_by_id: null,
  decided_at: null,
  can_resolve: true,
  resolutions: ['keep', 'supersede', 'both', 'merge'],
  reopened: false,
  current: true,
}

/** A page and a document an answer found to disagree. */
const contract = fact('contract', 'This contract lasts two years. The', 'rc')
const mail = fact('mail', 'Hello Marco. The penalty', 'rm')
const sources = {
  ...pair,
  id: 'sources',
  reason: null,
  resolutions: ['supersede', 'both'],
  facts: [
    {
      ...contract,
      item: { ...contract.item, kind: 'item', title: 'Mail from Alfa', review_revision: null },
      dated_at: '2026-03-05T09:00:00Z',
      passage: 'The penalty is 3 percent.',
    },
    {
      ...mail,
      item: { ...mail.item, kind: 'item', title: 'Contract', review_revision: null },
      dated_at: '2026-01-10T09:00:00Z',
      passage: 'The penalty is 5 percent.',
      page_id: 'page',
    },
  ],
}

function renderPage(entry = '/') {
  const workspace = { id: 'workspace', slug: 'workspace', kind: 'personal' } as Workspace
  render(
    <MemoryRouter initialEntries={[entry]}>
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
            <ContradictionsPage />
          </TooltipProvider>
        </ShellPageContext.Provider>
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

/** The requests every render makes, then ``handle`` for the rest. */
function stubApi(handle: (request: Request, pathname: string) => Promise<Response> | Response) {
  vi.stubGlobal('fetch', async (request: Request) => {
    const { pathname } = new URL(request.url)
    if (pathname === '/api/v1/workspaces/workspace/projects') {
      return Response.json([{ id: 'project', name: 'Sales', role: 'editor' }])
    }
    if (pathname === '/api/v1/workspaces/workspace/members') return Response.json([])
    if (pathname === '/api/v1/memory/contradictions/count') return Response.json({ count: 1 })
    return handle(request, pathname)
  })
}

it('shows both facts side by side and saves a supersession with its date', async () => {
  await i18n.changeLanguage('en')
  const decisions: unknown[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    const { pathname } = new URL(request.url)
    if (pathname === '/api/v1/workspaces/workspace/projects') {
      return Response.json([{ id: 'project', name: 'Sales', role: 'editor' }])
    }
    if (pathname === '/api/v1/workspaces/workspace/members') return Response.json([])
    if (pathname === '/api/v1/memory/contradictions/count') {
      return Response.json({ count: decisions.length ? 0 : 1 })
    }
    if (pathname === '/api/v1/memory/contradictions') {
      return Response.json({ items: decisions.length ? [] : [pair], next_cursor: null })
    }
    if (pathname === '/api/v1/memory/contradictions/pair/resolve') {
      decisions.push(await request.json())
      return Response.json({ ...pair, status: 'resolved', resolution: 'supersede' })
    }
    throw new Error(`Unexpected request: ${pathname}`)
  })
  renderPage()

  expect(await screen.findByRole('heading', { name: 'Two facts disagree' })).toBeVisible()
  expect(screen.getByText('The payment terms differ.')).toBeVisible()
  const first = screen.getByRole('region', { name: 'Fact 1' })
  const second = screen.getByRole('region', { name: 'Fact 2' })
  expect(within(first).getByText('Farmacie Riunite pays at 30 days.')).toBeVisible()
  expect(within(second).getByText('Farmacie Riunite pays at 60 days.')).toBeVisible()

  fireEvent.click(screen.getByRole('button', { name: /replace from a date/i }))
  const save = screen.getByRole('button', { name: /save decision/i })
  expect(save).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Applies from'), { target: { value: '2026-12-01' } })
  fireEvent.click(save)

  expect(await screen.findByRole('heading', { name: "You're all caught up" })).toBeVisible()
  expect(decisions).toEqual([
    {
      resolution: 'supersede',
      revisions: ['r30', 'r60'],
      winner_id: 'sixty',
      effective_on: '2026-12-01',
    },
  ])
})

it('keeps both facts only with the context in which each holds', async () => {
  await i18n.changeLanguage('en')
  const decisions: unknown[] = []
  stubApi(async (request, pathname) => {
    if (pathname === '/api/v1/memory/contradictions') {
      return Response.json({ items: decisions.length ? [] : [pair], next_cursor: null })
    }
    if (pathname === '/api/v1/memory/contradictions/pair/resolve') {
      decisions.push(await request.json())
      return Response.json({ ...pair, status: 'resolved', resolution: 'both' })
    }
    throw new Error(`Unexpected request: ${pathname}`)
  })
  renderPage()

  fireEvent.click(await screen.findByRole('button', { name: /keep both/i }))
  const save = screen.getByRole('button', { name: /save decision/i })
  fireEvent.change(screen.getByLabelText('When fact 1 holds'), {
    target: { value: 'Invoices until November' },
  })
  expect(save).toBeDisabled()
  fireEvent.change(screen.getByLabelText('When fact 2 holds'), { target: { value: '   ' } })
  expect(save).toBeDisabled()
  fireEvent.change(screen.getByLabelText('When fact 2 holds'), {
    target: { value: 'Invoices from December' },
  })
  fireEvent.click(save)

  expect(await screen.findByRole('heading', { name: "You're all caught up" })).toBeVisible()
  expect(decisions).toEqual([
    {
      resolution: 'both',
      revisions: ['r30', 'r60'],
      first_context: 'Invoices until November',
      second_context: 'Invoices from December',
    },
  ])
})

it('lists every pair loaded, past the first page', async () => {
  await i18n.changeLanguage('en')
  const many = Array.from({ length: 22 }, (_, index) => ({
    ...pair,
    id: `pair-${index}`,
    facts: [fact(`a-${index}`, `Statement ${index}.`, 'ra'), pair.facts[1]!],
  }))
  stubApi((request, pathname) => {
    const cursor = new URL(request.url).searchParams.get('cursor')
    if (pathname === '/api/v1/memory/contradictions') {
      return Response.json(
        cursor
          ? { items: many.slice(21), next_cursor: null }
          : { items: many.slice(0, 21), next_cursor: 'next' },
      )
    }
    throw new Error(`Unexpected request: ${pathname}`)
  })
  renderPage()

  expect(await screen.findByRole('button', { name: /Statement 20\./ })).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Load the next ones' }))
  expect(await screen.findByRole('button', { name: /Statement 21\./ })).toBeVisible()
})

it('opens the pair a link names even beyond the loaded queue, never another one', async () => {
  await i18n.changeLanguage('en')
  const named = {
    ...pair,
    id: 'named',
    facts: [
      fact('office', 'The office opens at nine.', 'r9'),
      fact('late', 'It opens at ten.', 'r10'),
    ],
  }
  stubApi((_request, pathname) => {
    if (pathname === '/api/v1/memory/contradictions') {
      return Response.json({ items: [pair], next_cursor: 'next' })
    }
    if (pathname === '/api/v1/memory/contradictions/named') return Response.json(named)
    if (pathname === '/api/v1/memory/contradictions/gone') {
      return Response.json(
        { detail: 'Contradiction not found', code: 'contradiction.not_found' },
        { status: 404 },
      )
    }
    throw new Error(`Unexpected request: ${pathname}`)
  })
  renderPage('/?case=named')
  const first = await screen.findByRole('region', { name: 'Fact 1' })
  expect(within(first).getByText('The office opens at nine.')).toBeVisible()
  cleanup()

  renderPage('/?case=gone')
  expect(
    await screen.findByRole('heading', { name: 'This comparison isn’t available' }),
  ).toBeVisible()
  expect(screen.queryByText('Farmacie Riunite pays at 30 days.')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /keep one fact/i })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Back to the queue' }))
  expect(await screen.findByText('Farmacie Riunite pays at 30 days.')).toBeVisible()
})

it('reads the pair again after a refused decision and binds the next one to it', async () => {
  await i18n.changeLanguage('en')
  const decisions: { revisions: string[] }[] = []
  let edited = false
  const fresh = {
    ...pair,
    facts: [fact('thirty', 'Farmacie Riunite pays at 45 days.', 'r45'), pair.facts[1]!],
  }
  stubApi(async (request, pathname) => {
    if (pathname === '/api/v1/memory/contradictions') {
      return Response.json({
        items: decisions.length > 1 ? [] : [edited ? fresh : pair],
        next_cursor: null,
      })
    }
    if (pathname === '/api/v1/memory/contradictions/pair/resolve') {
      decisions.push(await request.json())
      if (decisions.length === 1) {
        edited = true
        return Response.json(
          { detail: 'One of the facts changed.', code: 'contradiction.changed' },
          { status: 409 },
        )
      }
      return Response.json({ ...fresh, status: 'resolved', resolution: 'keep' })
    }
    throw new Error(`Unexpected request: ${pathname}`)
  })
  renderPage()

  fireEvent.click(await screen.findByRole('button', { name: /keep one fact/i }))
  fireEvent.click(screen.getByRole('button', { name: /save decision/i }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'One of the facts changed since you opened it.',
  )
  // The form closed on the facts as they read now.
  expect(screen.getByText('Farmacie Riunite pays at 45 days.')).toBeVisible()
  expect(screen.queryByRole('button', { name: /save decision/i })).not.toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: /keep one fact/i }))
  fireEvent.click(screen.getByRole('button', { name: /save decision/i }))
  expect(await screen.findByRole('heading', { name: "You're all caught up" })).toBeVisible()
  expect(decisions.map((decision) => decision.revisions)).toEqual([
    ['r30', 'r60'],
    ['r45', 'r60'],
  ])
})

it('keeps saying why a decision was refused once the pair is gone, until the reviewer moves on', async () => {
  await i18n.changeLanguage('en')
  const other = {
    ...pair,
    id: 'other',
    facts: [
      fact('office', 'The office opens at nine.', 'r9'),
      fact('late', 'It opens at ten.', 'r10'),
    ],
  }
  let refused = false
  let gone = false
  stubApi(async (_request, pathname) => {
    if (pathname === '/api/v1/memory/contradictions') {
      // The edited fact was compared again: its old pair is gone, under a new id.
      return Response.json({ items: refused ? [other] : [pair, other], next_cursor: null })
    }
    if (pathname === '/api/v1/memory/contradictions/pair') {
      gone = true
      return Response.json(
        { detail: 'Contradiction not found', code: 'contradiction.not_found' },
        { status: 404 },
      )
    }
    if (pathname === '/api/v1/memory/contradictions/pair/resolve') {
      refused = true
      return Response.json(
        { detail: 'One of the facts changed.', code: 'contradiction.changed' },
        { status: 409 },
      )
    }
    throw new Error(`Unexpected request: ${pathname}`)
  })
  renderPage()

  fireEvent.click(await screen.findByRole('button', { name: /keep one fact/i }))
  fireEvent.click(screen.getByRole('button', { name: /save decision/i }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'One of the facts changed since you opened it.',
  )
  // Once the queue is read again, no other pair takes the place of the refused one.
  await waitFor(() => expect(gone).toBe(true))
  await new Promise((resolve) => setTimeout(resolve))
  expect(screen.getByRole('alert')).toHaveTextContent('One of the facts changed')
  expect(screen.queryByText('The office opens at nine.')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /keep one fact/i })).not.toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'Back to the queue' }))
  const first = await screen.findByRole('region', { name: 'Fact 1' })
  expect(within(first).getByText('The office opens at nine.')).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('never shows nor decides under this heading a pair a link names in another workspace', async () => {
  await i18n.changeLanguage('en')
  const elsewhere = { ...pair, id: 'elsewhere', workspace_id: 'other' }
  stubApi((_request, pathname) => {
    if (pathname === '/api/v1/auth/me') {
      return Response.json({
        user: { id: 'me' },
        workspaces: [
          { id: 'workspace', slug: 'workspace', kind: 'personal' },
          { id: 'other', slug: 'acme', kind: 'company' },
        ],
      })
    }
    if (pathname === '/api/v1/memory/contradictions') {
      return Response.json({ items: [], next_cursor: null })
    }
    if (pathname === '/api/v1/memory/contradictions/elsewhere') return Response.json(elsewhere)
    throw new Error(`Unexpected request: ${pathname}`)
  })
  renderPage('/?case=elsewhere')

  expect(
    await screen.findByRole('heading', { name: 'This comparison is in another project' }),
  ).toBeVisible()
  expect(screen.queryByText('Farmacie Riunite pays at 30 days.')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /keep one fact/i })).not.toBeInTheDocument()
  expect(await screen.findByRole('link', { name: 'Open it there' })).toHaveAttribute(
    'href',
    '/w/acme/review/contradictions?case=elsewhere',
  )
})

it('says when a decision was taken on wording edited since', async () => {
  await i18n.changeLanguage('en')
  const decided = {
    ...pair,
    status: 'resolved',
    resolution: 'keep',
    winner_id: 'sixty',
    decided_at: '2026-11-21T10:00:00Z',
  }
  stubApi((_request, pathname) => {
    if (pathname === '/api/v1/memory/contradictions') {
      return Response.json({
        items: [
          { ...decided, id: 'later', current: true },
          { ...decided, current: false },
        ],
        next_cursor: null,
      })
    }
    throw new Error(`Unexpected request: ${pathname}`)
  })
  renderPage('/?view=decisions')

  expect(await screen.findByText(/as they were compared/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: /kept one · edited since/ }))
  expect(await screen.findByText(/Decision taken on earlier wording/)).toBeVisible()
  expect(screen.queryByText(/as they were compared/)).not.toBeInTheDocument()
})

it('decides on two sources with their words, the latest one chosen to begin with', async () => {
  await i18n.changeLanguage('en')
  const decisions: unknown[] = []
  stubApi(async (request, pathname) => {
    if (pathname === '/api/v1/memory/contradictions') {
      return Response.json({ items: decisions.length ? [] : [sources], next_cursor: null })
    }
    if (pathname === '/api/v1/memory/contradictions/sources/resolve') {
      decisions.push(await request.json())
      return Response.json({ ...sources, status: 'resolved', resolution: 'supersede' })
    }
    throw new Error(`Unexpected request: ${pathname}`)
  })
  renderPage()

  expect(
    await screen.findByRole('heading', { name: 'Two sources say different things' }),
  ).toBeVisible()
  const second = screen.getByRole('region', { name: 'Source 2' })
  expect(within(second).getByText('The penalty is 5 percent.')).toBeVisible()
  expect(within(second).getByRole('link', { name: 'Open the source' })).toHaveAttribute(
    'href',
    '/pages/page',
  )
  // Nothing of a source can be set aside or written again.
  expect(screen.queryByRole('button', { name: /keep|merge/i })).not.toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'One applies from a date' }))
  expect(screen.getByRole('radio', { name: /Source 1/ })).toBeChecked()
  fireEvent.change(screen.getByLabelText('Applies from'), { target: { value: '2026-03-01' } })
  fireEvent.click(screen.getByRole('button', { name: /save decision/i }))
  expect(await screen.findByRole('heading', { name: "You're all caught up" })).toBeVisible()
  expect(decisions).toEqual([
    {
      resolution: 'supersede',
      revisions: ['rc', 'rm'],
      winner_id: 'contract',
      effective_on: '2026-03-01',
    },
  ])
})

it('says that two sources do not contradict each other without asking for more', async () => {
  await i18n.changeLanguage('it')
  const decisions: unknown[] = []
  stubApi(async (request, pathname) => {
    if (pathname === '/api/v1/memory/contradictions') {
      return Response.json({ items: decisions.length ? [] : [sources], next_cursor: null })
    }
    if (pathname === '/api/v1/memory/contradictions/sources/resolve') {
      decisions.push(await request.json())
      return Response.json({ ...sources, status: 'resolved', resolution: 'both' })
    }
    throw new Error(`Unexpected request: ${pathname}`)
  })
  renderPage()

  fireEvent.click(await screen.findByRole('button', { name: 'Non è un conflitto' }))
  fireEvent.click(screen.getByRole('button', { name: /salva decisione/i }))
  await waitFor(() =>
    expect(decisions).toEqual([{ resolution: 'both', revisions: ['rc', 'rm'], no_conflict: true }]),
  )
})

it('undoes a decision, and shows the pair open again', async () => {
  await i18n.changeLanguage('en')
  const decided = {
    ...sources,
    status: 'resolved',
    resolution: 'supersede',
    winner_id: 'mail',
    effective_on: '2026-03-01',
    decided_at: '2026-11-21T10:00:00Z',
  }
  let undone = false
  stubApi((request, pathname) => {
    if (pathname === '/api/v1/memory/contradictions') {
      const open = new URL(request.url).searchParams.get('status') === 'open'
      const items = open === undone ? [undone ? sources : decided] : []
      return Response.json({ items, next_cursor: null })
    }
    if (pathname === '/api/v1/memory/contradictions/sources/reopen') {
      undone = true
      return Response.json(sources)
    }
    throw new Error(`Unexpected request: ${pathname}`)
  })
  renderPage('/?view=decisions')

  expect(await screen.findByText(/Source 2 applies from/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Undo the decision' }))
  expect(await screen.findByRole('button', { name: 'One applies from a date' })).toBeVisible()
  expect(screen.queryByText(/Source 2 applies from/)).not.toBeInTheDocument()
})

it('says why a decided pair is to be decided again', async () => {
  await i18n.changeLanguage('en')
  stubApi((_request, pathname) => {
    if (pathname === '/api/v1/memory/contradictions') {
      return Response.json({
        items: [
          {
            ...sources,
            resolution: 'both',
            decided_at: '2026-11-21T10:00:00Z',
            reopened: true,
            current: false,
          },
        ],
        next_cursor: null,
      })
    }
    throw new Error(`Unexpected request: ${pathname}`)
  })
  renderPage()

  expect(await screen.findByText(/the decision no longer counts/)).toBeVisible()
  expect(screen.getByText('Decided before')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Undo the decision' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'One applies from a date' })).toBeVisible()
})
