import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import type { AskRequest, AskTurn } from '@/features/ask/api'
import * as stream from '@/features/ask/stream'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import { isDismissed } from './dismissal'
import { SetupChecklist } from './SetupChecklist'

/** The memory items the person can read, as the API lists them. */
let memory: {
  id: string
  level_rank: number
  connection_id: string | null
  author_user_id?: string
  project_id?: string
}[] = []

let posted: string[] = []
/** Every request the checklist made. */
let seen: string[] = []
/** The questions asked from the checklist, as sent to Ask. */
let asks: AskRequest[] = []

afterEach(() => {
  posted = []
  seen = []
  asks = []
  vi.restoreAllMocks()
  memory = []
  vi.unstubAllGlobals()
  localStorage.clear()
})

const workspace = {
  id: 'studio',
  slug: 'studio',
  name: 'Studio',
  kind: 'company',
  role: 'owner',
  role_needed: { create_projects: 'admin', export: 'guest' },
  clearance_rank: 1,
} as Partial<Workspace> as Workspace

const project = {
  id: 'general',
  slug: 'general',
  name: 'General',
  is_default: true,
  role: 'owner',
  workspace_id: 'studio',
  default_level_rank: 0,
}
const notes = {
  id: 'notes',
  slug: 'notes',
  name: 'Notes',
  is_default: false,
  role: 'owner',
  workspace_id: 'studio',
  default_level_rank: 0,
}

const source = {
  state: 'available',
  number: 1,
  title: 'Listino 2027',
  excerpt: 'Arco costs 1,480 euro.',
  kind: 'page',
  item_id: 'listino',
  chunk_id: null,
  conversation_id: null,
  level_rank: 0,
  occurred_at: null,
  origin: null,
  page_id: null,
  project_id: 'notes',
  source_type: 'manual',
  url: null,
  verification_state: null,
  verified: null,
  whiteboard_id: null,
  workspace_id: 'studio',
} as AskTurn['sources'][number]

/** Ask answers whatever is asked, from the given sources, and keeps what it was asked. */
function answering(sources: AskTurn['sources'] = [source], answer = 'Arco costs 1,480 euro [1].') {
  vi.spyOn(stream, 'askStream').mockImplementation(async (request) => {
    asks.push(request)
    return {
      id: 't1',
      conversation_id: 'c1',
      question: request.question,
      created_at: '2026-11-30T10:00:00Z',
      mode: 'answer',
      outcome: 'answered',
      stopped: false,
      answer,
      ceiling_limited: false,
      conversation_title: request.question,
      feedback: null,
      logged_unanswered: false,
      model: null,
      model_level_rank: null,
      model_workspace_id: null,
      notice: null,
      proposals: [],
      query: request.question,
      retryable: false,
      sources,
      sources_unavailable: false,
      steps: [],
      withheld: false,
      workspaces_left_out: false,
      disagreements: [],
      people: null,
    } as AskTurn
  })
}

const questionField = () => screen.findByRole('textbox', { name: 'Your question' })

async function ask(question: string) {
  fireEvent.change(await questionField(), { target: { value: question } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
}

function Where() {
  return <output data-testid="where">{useLocation().pathname}</output>
}

function mount(fetcher: (url: URL) => Response, who: Workspace = workspace) {
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    seen.push(url.pathname)
    if (request.method === 'POST' && url.pathname.endsWith('/pages')) {
      posted.push(url.pathname)
      return Response.json({
        ...page,
        project_id: url.pathname.split('/')[4],
        parent_id: null,
      })
    }
    if (!url.pathname.endsWith('/memory/items')) return fetcher(url)
    const author = url.searchParams.get('author_user_id')
    const all = author ? memory.filter((item) => item.author_user_id === author) : memory
    const start = Number(url.searchParams.get('cursor') ?? 0)
    const limit = Number(url.searchParams.get('limit') ?? 50)
    const next = start + limit
    return Response.json({
      items: all.slice(start, next),
      next_cursor: next < all.length ? String(next) : null,
    })
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [who] })
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ShellPageContext.Provider
          value={{
            workspace: who,
            setTitle: () => {},
            topBarSlots: { actions: null, level: null, presence: null },
          }}
        >
          <TooltipProvider>
            <Toaster>
              <Where />
              <SetupChecklist workspace={who} />
            </Toaster>
          </TooltipProvider>
        </ShellPageContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return () => {
    view.unmount()
    client.clear()
  }
}

it('says so when progress cannot be read, and restores it on retry', async () => {
  await i18n.changeLanguage('en')
  let fail = true
  const unmount = mount((url) => {
    const path = url.pathname
    if (path.endsWith('/ask/conversations')) {
      return fail ? Response.json({}, { status: 500 }) : Response.json({ items: [], total: 0 })
    }
    if (path.endsWith('/instance')) return Response.json({ capabilities: [], services: {} })
    if (path.endsWith('/projects')) return Response.json([project])
    if (path.endsWith('/rules'))
      return Response.json({ external_processing_max_rank: null, models: [] })
    if (path.endsWith('/models')) return Response.json([{ slot: 'chat', configured: true }])
    if (path.endsWith('/pages')) return Response.json([])
    return Response.json([])
  })
  try {
    expect(await screen.findByText("We couldn't check your progress.")).toBeVisible()
    fail = false
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('1 of 6 done')).toBeVisible()
    expect(screen.queryByRole('alert')).toBeNull()
  } finally {
    unmount()
  }
})

it('hides the first steps with a way to undo it', async () => {
  await i18n.changeLanguage('en')
  const unmount = mount((url) => {
    const path = url.pathname
    if (path.endsWith('/instance')) return Response.json({ capabilities: [], services: {} })
    if (path.endsWith('/ask/conversations')) return Response.json({ items: [], total: 0 })
    if (path.endsWith('/projects')) return Response.json([project])
    if (path.endsWith('/rules'))
      return Response.json({ external_processing_max_rank: null, models: [] })
    if (path.endsWith('/models')) return Response.json([{ slot: 'chat', configured: true }])
    return Response.json([])
  })
  try {
    fireEvent.click(await screen.findByRole('button', { name: 'Hide' }))
    expect(screen.queryByRole('region', { name: 'First steps' })).toBeNull()
    expect(isDismissed('ada', 'studio')).toBe(true)
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }))
    expect(await screen.findByRole('region', { name: 'First steps' })).toBeVisible()
    expect(isDismissed('ada', 'studio')).toBe(false)
  } finally {
    unmount()
  }
})

it('reads nothing while the guide is hidden, and starts again when it is shown', async () => {
  await i18n.changeLanguage('en')
  localStorage.setItem('syna.setup-checklist.ada.studio', 'hidden')
  const unmount = mount(quiet)
  try {
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(screen.queryByRole('region', { name: 'First steps' })).toBeNull()
    expect(seen).toEqual([])
  } finally {
    unmount()
  }
  localStorage.clear()
  const shown = mount(quiet)
  try {
    expect(await screen.findByRole('region', { name: 'First steps' })).toBeVisible()
    expect(seen.some((path) => path.endsWith('/memory/items'))).toBe(true)
    expect(seen.some((path) => path.endsWith('/ask/conversations'))).toBe(true)
  } finally {
    shown()
  }
})

const editor = { ...workspace, role: 'editor' } as Workspace
const page = { id: 'p1', title: 'Plan', level_rank: 0, has_children: false, node: 'page' }

it('asks across the workspace and takes an editor model from the workspace rules', async () => {
  await i18n.changeLanguage('en')
  answering()
  const unmount = mount((url) => {
    const path = url.pathname
    if (path.endsWith('/instance')) {
      return Response.json({ capabilities: [], services: { chat_model: false } })
    }
    if (path.endsWith('/ask/conversations')) return Response.json({ items: [], total: 0 })
    if (path.endsWith('/projects')) {
      return Response.json([
        { ...project, role: 'editor' },
        { ...notes, role: 'editor' },
      ])
    }
    if (path.endsWith('/rules')) {
      return Response.json({
        external_processing_max_rank: null,
        models: [{ slot: 'chat', configured: true }],
      })
    }
    if (path.endsWith('/pages')) return Response.json([page])
    return Response.json([])
  }, editor)
  try {
    expect(await questionField()).toBeVisible()
    await ask('What is in the workspace?')
    await waitFor(() => expect(asks).toHaveLength(1))
    expect(asks[0]).toMatchObject({ workspace_id: 'studio', project_id: null })
    expect(screen.queryByText('An admin needs to set up a model')).toBeNull()
  } finally {
    unmount()
  }
})

const editorProjects = (url: URL) =>
  url.pathname.endsWith('/projects')
    ? Response.json([
        { ...project, role: 'editor' },
        { ...notes, role: 'editor' },
      ])
    : url.pathname.endsWith('/levels')
      ? Response.json([{ rank: 0, name: 'Public', slug: 'public' }])
      : quiet(url)

it('asks in the project of the page written from the guide, kept for next time', async () => {
  await i18n.changeLanguage('en')
  answering()
  memory = [{ id: 'i1', level_rank: 0, connection_id: null, author_user_id: 'grace' }]
  const writer = mount(editorProjects, editor)
  try {
    // A page written elsewhere, or none, leaves the question on the whole workspace.
    await ask('First')
    await waitFor(() => expect(asks).toHaveLength(1))
    expect(asks[0]).toMatchObject({ workspace_id: 'studio', project_id: null })
    fireEvent.click(screen.getByRole('button', { name: /Write a page/ }))
    fireEvent.click(await screen.findByRole('radio', { name: /Notes/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Create page' }))
    await waitFor(() => expect(posted).toEqual(['/api/v1/projects/notes/pages']))
    await ask('Second')
    await waitFor(() => expect(asks).toHaveLength(2))
    expect(asks[1]).toMatchObject({ workspace_id: 'studio', project_id: 'notes' })
  } finally {
    writer()
  }
  const later = mount(editorProjects, editor)
  try {
    await ask('Third')
    await waitFor(() => expect(asks).toHaveLength(3))
    expect(asks[2]).toMatchObject({ workspace_id: 'studio', project_id: 'notes' })
  } finally {
    later()
  }
})

it('keeps the project of a page started at once, and not for another person', async () => {
  await i18n.changeLanguage('en')
  answering()
  memory = [{ id: 'i1', level_rank: 0, connection_id: null, author_user_id: 'grace' }]
  // Only one project takes pages from this editor: the page starts there without asking.
  const only = (url: URL) =>
    url.pathname.endsWith('/projects')
      ? Response.json([
          { ...notes, role: 'editor', default_level_rank: 3 },
          { ...project, role: 'editor' },
        ])
      : quiet(url)
  const writer = mount(only, editor)
  try {
    fireEvent.click(await screen.findByRole('button', { name: /Write a page/ }))
    await waitFor(() => expect(posted).toEqual(['/api/v1/projects/general/pages']))
    await ask('Where is it?')
    await waitFor(() => expect(asks).toHaveLength(1))
    expect(asks[0]).toMatchObject({ workspace_id: 'studio', project_id: 'general' })
  } finally {
    writer()
  }
  expect(localStorage.getItem('syna.setup-first-page.ada.studio')).toBe('general')
  expect(localStorage.getItem('syna.setup-first-page.grace.studio')).toBeNull()
  expect(localStorage.getItem('syna.setup-first-page.ada.other')).toBeNull()
})

const turn = (sources: { state: string }[]) => ({
  outcome: 'answered',
  stopped: false,
  withheld: false,
  sources,
})

function history(
  conversation: (id: string) => Response,
  count: number,
): (url: URL) => Response | undefined {
  return (url) => {
    const path = url.pathname
    if (path.endsWith('/ask/conversations')) {
      const offset = Number(url.searchParams.get('offset') ?? 0)
      const limit = Number(url.searchParams.get('limit') ?? 30)
      const items = Array.from({ length: count }, (_, index) => ({ id: `c${index + 1}` })).slice(
        offset,
        offset + limit,
      )
      return Response.json({ items, total: count })
    }
    const detail = /\/ask\/conversations\/(c\d+)$/.exec(path)
    const id = detail?.[1]
    return id ? conversation(id) : undefined
  }
}

const quiet = (url: URL) => {
  const path = url.pathname
  if (path.endsWith('/instance')) return Response.json({ capabilities: [], services: {} })
  if (path.endsWith('/ask/conversations')) return Response.json({ items: [], total: 0 })
  if (path.endsWith('/projects')) return Response.json([project])
  if (path.endsWith('/rules')) {
    return Response.json({
      external_processing_max_rank: null,
      models: [{ slot: 'chat', configured: true }],
    })
  }
  if (path.endsWith('/models')) return Response.json([{ slot: 'chat', configured: true }])
  if (path.endsWith('/pages')) return Response.json([page])
  return Response.json([])
}

it('finds a verified answer behind more than five newer conversations', async () => {
  await i18n.changeLanguage('en')
  const unmount = mount((url) => {
    const read = history(
      (id) =>
        Response.json({
          id,
          turns: [turn(id === 'c12' ? [{ state: 'available' }] : [])],
        }),
      12,
    )(url)
    return read ?? quiet(url)
  })
  try {
    await waitFor(() => expect(document.querySelector('[class*="h-40"]')).toBeNull())
    expect(screen.queryByRole('region', { name: 'First steps' })).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  } finally {
    unmount()
  }
})

it('follows the history past its first page to find a verified answer', async () => {
  await i18n.changeLanguage('en')
  const unmount = mount((url) => {
    const read = history(
      (id) =>
        Response.json({
          id,
          turns: [turn(id === 'c130' ? [{ state: 'available' }] : [])],
        }),
      150,
    )(url)
    return read ?? quiet(url)
  })
  try {
    await waitFor(() => expect(document.querySelector('[class*="h-40"]')).toBeNull())
    expect(screen.queryByRole('region', { name: 'First steps' })).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  } finally {
    unmount()
  }
})

it('leaves the feed once the answer is verified, even if an optional request failed', async () => {
  await i18n.changeLanguage('en')
  const unmount = mount((url) => {
    if (url.pathname.endsWith('/invites')) return Response.json({}, { status: 500 })
    const read = history(
      (id) => Response.json({ id, turns: [turn([{ state: 'available' }])] }),
      1,
    )(url)
    return read ?? quiet(url)
  })
  try {
    await waitFor(() => expect(document.querySelector('[class*="h-40"]')).toBeNull())
    expect(screen.queryByRole('region', { name: 'First steps' })).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  } finally {
    unmount()
  }
})

it('offers a retry when a conversation could not be read', async () => {
  await i18n.changeLanguage('en')
  const unmount = mount((url) => {
    const read = history(
      (id) =>
        id === 'c1' ? Response.json({}, { status: 500 }) : Response.json({ id, turns: [turn([])] }),
      2,
    )(url)
    return read ?? quiet(url)
  })
  try {
    expect(await screen.findByText("We couldn't check your progress.")).toBeVisible()
  } finally {
    unmount()
  }
})

it('offers a retry when the page tree could not be read', async () => {
  await i18n.changeLanguage('en')
  const unmount = mount((url) =>
    url.pathname.endsWith('/pages') ? Response.json({}, { status: 500 }) : quiet(url),
  )
  try {
    expect(await screen.findByText("We couldn't check your progress.")).toBeVisible()
    expect(screen.queryByText('Needs readable content')).toBeNull()
  } finally {
    unmount()
  }
})

it('completes the content step from a readable item when the page tree cannot be read', async () => {
  await i18n.changeLanguage('en')
  memory = [{ id: 'i1', level_rank: 0, connection_id: null, author_user_id: 'grace' }]
  const unmount = mount((url) =>
    url.pathname.endsWith('/pages') ? Response.json({}, { status: 500 }) : quiet(url),
  )
  try {
    expect(await screen.findByText('2 of 6 done')).toBeVisible()
    expect(screen.queryByText("We couldn't check your progress.")).toBeNull()
  } finally {
    unmount()
  }
})

const withAgents = (url: URL) =>
  url.pathname.endsWith('/instance')
    ? Response.json({ capabilities: ['mcp'], services: {} })
    : quiet(url)

it('counts seven steps for an owner and four for someone using Syna alone', async () => {
  await i18n.changeLanguage('en')
  const owner = mount(withAgents)
  try {
    expect(await screen.findByText('2 of 7 done')).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Connect an agent' })).toBeInTheDocument()
  } finally {
    owner()
  }
  const alone = mount(withAgents, { ...workspace, kind: 'personal' } as Workspace)
  try {
    // The ready model stays listed and counted; no source is offered.
    expect(await screen.findByText('2 of 4 done')).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Prepare Ask' })).toBeVisible()
    expect(screen.queryByRole('heading', { name: 'Connect a source' })).toBeNull()
  } finally {
    alone()
  }
})

it('asks the first question in its row, with suggestions, and keeps the answer and source in view', async () => {
  await i18n.changeLanguage('en')
  answering()
  const unmount = mount((url) => {
    const path = url.pathname
    if (path.endsWith('/ask/conversations')) {
      return Response.json({ items: asks.length ? [{ id: 'c1' }] : [], total: asks.length })
    }
    if (path.endsWith('/ask/conversations/c1')) {
      return Response.json({ id: 'c1', turns: [turn([{ state: 'available' }])] })
    }
    return quiet(url)
  })
  try {
    expect(await screen.findByText('2 of 6 done')).toBeVisible()
    expect(screen.queryByRole('link', { name: /Open Ask/ })).toBeNull()
    fireEvent.click(await screen.findByRole('button', { name: 'What is this workspace about?' }))
    expect(await questionField()).toHaveValue('What is this workspace about?')
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
    expect(await screen.findByText(/Arco costs 1,480 euro/)).toBeVisible()
    expect(asks[0]).toMatchObject({ question: 'What is this workspace about?', mode: 'answer' })
    expect(screen.getByText('Listino 2027')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Continue in Ask' })).toHaveAttribute(
      'href',
      '/w/studio/ask/c1',
    )
    // Once the answer is verified the guide ticks it, and stays until the person is done reading.
    expect(await screen.findByText('3 of 6 done')).toBeVisible()
    expect(screen.getByRole('region', { name: 'First steps' })).toBeVisible()
  } finally {
    unmount()
  }
})

it('opens a page source of the first answer in its project, as Ask does', async () => {
  await i18n.changeLanguage('en')
  answering([{ ...source, page_id: 'listino-page' }])
  const unmount = mount((url) =>
    url.pathname.endsWith('/projects') ? Response.json([project, notes]) : quiet(url),
  )
  try {
    await ask('How much is Arco?')
    expect(await screen.findByRole('link', { name: 'Listino 2027' })).toHaveAttribute(
      'href',
      '/w/studio/p/notes/pages/listino-page',
    )
  } finally {
    unmount()
  }
})

it('keeps the question locked until a model is ready', async () => {
  await i18n.changeLanguage('en')
  const unmount = mount((url) =>
    url.pathname.endsWith('/models')
      ? Response.json([{ slot: 'chat', configured: false }])
      : url.pathname.endsWith('/rules')
        ? Response.json({
            external_processing_max_rank: null,
            models: [{ slot: 'chat', configured: false }],
          })
        : quiet(url),
  )
  try {
    expect(await screen.findByText('Needs a model for answers')).toBeVisible()
    expect(screen.queryByRole('textbox', { name: 'Your question' })).toBeNull()
  } finally {
    unmount()
  }
})

const viewer = { ...workspace, role: 'viewer' } as Workspace

it('guides a viewer through the projects, shared content and the first answer', async () => {
  await i18n.changeLanguage('en')
  memory = [{ id: 'i1', level_rank: 0, connection_id: 'shared' }]
  const unmount = mount(
    (url) => (url.pathname.endsWith('/pages') ? Response.json([]) : quiet(url)),
    viewer,
  )
  try {
    expect(await screen.findByRole('link', { name: /Open projects/ })).toHaveAttribute(
      'href',
      '/w/studio/projects',
    )
    expect(screen.getByRole('link', { name: 'Open project' })).toHaveAttribute(
      'href',
      '/w/studio/p/general',
    )
    expect(await questionField()).toBeVisible()
    expect(screen.queryByText('Waiting for something shared with you')).toBeNull()
    expect(screen.getByText('0 of 3 done')).toBeVisible()
    // Following the link alone is not progress: the screens it leads to record it.
    fireEvent.click(screen.getByRole('link', { name: /Open projects/ }))
    expect(screen.getByText('0 of 3 done')).toBeVisible()
  } finally {
    unmount()
  }
})

it('counts browsing and opening shared content as separate steps for a viewer', async () => {
  await i18n.changeLanguage('en')
  localStorage.setItem('syna.setup-browsed.ada.studio', 'yes')
  const unmount = mount(quiet, viewer)
  try {
    expect(await screen.findByText('1 of 3 done')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Open project' })).toBeVisible()
    expect(screen.queryByRole('link', { name: /Open projects/ })).toBeNull()
  } finally {
    unmount()
  }
  localStorage.setItem('syna.setup-opened.ada.studio', 'yes')
  const again = mount(quiet, viewer)
  try {
    expect(await screen.findByText('2 of 3 done')).toBeVisible()
  } finally {
    again()
  }
})

it('lets a viewer browse shared pages that the model may not process', async () => {
  await i18n.changeLanguage('en')
  memory = [{ id: 'i1', level_rank: 3, connection_id: null }]
  const unmount = mount((url) => {
    if (url.pathname.endsWith('/rules')) {
      return Response.json({
        external_processing_max_rank: 1,
        models: [{ slot: 'chat', configured: true }],
      })
    }
    return url.pathname.endsWith('/pages')
      ? Response.json([{ ...page, level_rank: 3 }])
      : quiet(url)
  }, viewer)
  try {
    expect(await screen.findByRole('link', { name: /Open projects/ })).toBeVisible()
    expect(screen.getByRole('link', { name: 'Open project' })).toBeVisible()
    expect(screen.queryByText('Waiting for something shared with you')).toBeNull()
    expect(screen.getByText('Needs readable content')).toBeVisible()
  } finally {
    unmount()
  }
})

it('tells a viewer with no shared project, offers the search and can be hidden', async () => {
  await i18n.changeLanguage('en')
  const unmount = mount(
    (url) => (url.pathname.endsWith('/projects') ? Response.json([]) : quiet(url)),
    viewer,
  )
  try {
    expect(await screen.findByText(/You have nothing to open here yet/)).toBeVisible()
    expect(screen.getByRole('link', { name: 'Search this workspace' })).toHaveAttribute(
      'href',
      '/w/studio/search',
    )
    expect(screen.queryByText(/of 3 done/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Hide' }))
    expect(screen.queryByRole('region', { name: 'First steps' })).toBeNull()
    expect(isDismissed('ada', 'studio')).toBe(true)
  } finally {
    unmount()
  }
})

it('does not count a source whose items are above what the model may process', async () => {
  await i18n.changeLanguage('en')
  memory = [{ id: 'i1', level_rank: 3, connection_id: 'c1' }]
  const unmount = mount((url) => {
    const path = url.pathname
    if (path.endsWith('/rules')) {
      return Response.json({
        external_processing_max_rank: 1,
        models: [{ slot: 'chat', configured: true }],
      })
    }
    if (path.endsWith('/connections')) {
      return Response.json([
        {
          id: 'c1',
          state: 'active',
          capabilities: [],
          level_rank: 1,
          health: { running: false, item_count: 5 },
        },
      ])
    }
    return path.endsWith('/pages') ? Response.json([]) : quiet(url)
  })
  try {
    expect(await screen.findByText('Needs readable content')).toBeVisible()
    expect(screen.queryByRole('textbox', { name: 'Your question' })).toBeNull()
  } finally {
    unmount()
  }
})

it('finds an older readable item behind many newer ones above the processing ceiling', async () => {
  await i18n.changeLanguage('en')
  memory = [
    ...Array.from({ length: 550 }, (_, index) => ({
      id: `n${index}`,
      level_rank: 3,
      connection_id: null,
    })),
    { id: 'old', level_rank: 0, connection_id: null },
  ]
  const unmount = mount((url) => {
    if (url.pathname.endsWith('/rules')) {
      return Response.json({
        external_processing_max_rank: 1,
        models: [{ slot: 'chat', configured: true }],
      })
    }
    return url.pathname.endsWith('/pages') ? Response.json([]) : quiet(url)
  }, viewer)
  try {
    expect(await questionField()).toBeVisible()
    expect(screen.queryByText('Needs readable content')).toBeNull()
  } finally {
    unmount()
  }
})

it('leaves a new editor to write their own page in a populated workspace', async () => {
  await i18n.changeLanguage('en')
  memory = [{ id: 'i1', level_rank: 0, connection_id: null, author_user_id: 'grace' }]
  const unmount = mount((url) => quiet(url), editor)
  try {
    expect(await screen.findByRole('button', { name: /Write a page/ })).toBeVisible()
    expect(screen.getByText('0 of 3 done')).toBeVisible()
  } finally {
    unmount()
  }
})

it('counts a page a teammate wrote for an owner but not for an editor', async () => {
  await i18n.changeLanguage('en')
  memory = [{ id: 'i1', level_rank: 0, connection_id: null, author_user_id: 'grace' }]
  const owner = mount(quiet)
  try {
    expect(await screen.findByText('2 of 6 done')).toBeVisible()
    expect(screen.queryByRole('button', { name: /Write a page/ })).toBeNull()
  } finally {
    owner()
  }
  const writer = mount(quiet, editor)
  try {
    expect(await screen.findByRole('button', { name: /Write a page/ })).toBeVisible()
  } finally {
    writer()
  }
})

const withNotes = (url: URL) =>
  url.pathname.endsWith('/projects')
    ? Response.json([project, notes])
    : url.pathname.endsWith('/pages')
      ? Response.json([])
      : quiet(url)

it('asks where the page goes when there are several destinations', async () => {
  await i18n.changeLanguage('en')
  const unmount = mount((url) =>
    url.pathname.endsWith('/levels')
      ? Response.json([{ rank: 0, name: 'Public', slug: 'public' }])
      : withNotes(url),
  )
  try {
    fireEvent.click(await screen.findByRole('button', { name: /Write a page/ }))
    expect(await screen.findByRole('dialog')).toBeVisible()
    expect(posted).toEqual([])
    fireEvent.click(screen.getByRole('radio', { name: /Notes/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Create page' }))
    await waitFor(() =>
      expect(screen.getByTestId('where').textContent).toBe('/w/studio/p/notes/pages/p1'),
    )
    expect(posted).toEqual(['/api/v1/projects/notes/pages'])
  } finally {
    unmount()
  }
})

it('starts the page at once in the only project whose level the person may hold', async () => {
  await i18n.changeLanguage('en')
  // The newer project starts pages above the clearance of the workspace: the server would refuse.
  const unmount = mount((url) =>
    url.pathname.endsWith('/projects')
      ? Response.json([{ ...notes, default_level_rank: 3 }, project])
      : url.pathname.endsWith('/pages')
        ? Response.json([])
        : quiet(url),
  )
  try {
    fireEvent.click(await screen.findByRole('button', { name: /Write a page/ }))
    await waitFor(() =>
      expect(screen.getByTestId('where').textContent).toBe('/w/studio/p/general/pages/p1'),
    )
    expect(posted).toEqual(['/api/v1/projects/general/pages'])
    expect(screen.queryByRole('dialog')).toBeNull()
  } finally {
    unmount()
  }
})

it('offers a new project, not a page, when no project takes pages from an admin', async () => {
  await i18n.changeLanguage('en')
  // Every project starts pages above the clearance of the workspace: the server would refuse.
  const unmount = mount((url) =>
    url.pathname.endsWith('/projects')
      ? Response.json([
          { ...project, default_level_rank: 3 },
          { ...notes, default_level_rank: 3 },
        ])
      : url.pathname.endsWith('/pages')
        ? Response.json([])
        : quiet(url),
  )
  try {
    expect(await screen.findByText(/No project takes pages from you yet/)).toBeVisible()
    expect(screen.queryByRole('button', { name: /Write a page/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /New project/ }))
    expect(await screen.findByRole('dialog')).toBeVisible()
    expect(posted).toEqual([])
  } finally {
    unmount()
  }
})

it('opens the import of the project from the content step', async () => {
  await i18n.changeLanguage('en')
  const unmount = mount(withNotes)
  try {
    expect(await screen.findByRole('link', { name: 'Import' })).toHaveAttribute(
      'href',
      '/w/studio/p/notes/import',
    )
  } finally {
    unmount()
  }
})

it('opens the new project dialog from the project step', async () => {
  await i18n.changeLanguage('en')
  const unmount = mount(quiet)
  try {
    fireEvent.click(await screen.findByRole('button', { name: /New project/ }))
    expect(await screen.findByRole('dialog')).toBeVisible()
  } finally {
    unmount()
  }
})
