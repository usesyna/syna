import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { settingsKeys } from '@/features/settings/api'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import * as api from './api'
import type { ConversationDetail } from './api'
import { AskPage } from './AskPage'
import * as stream from './stream'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('keeps a new question separate when a stopped first reply finishes saving', async () => {
  await i18n.changeLanguage('en')
  const workspace = {
    id: 'w1',
    slug: 'north',
    name: 'North',
    kind: 'company',
    role: 'viewer',
  } as Workspace
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  client.setQueryData(queryKeys.me, { user: { id: 'me', name: 'Ada' }, workspaces: [workspace] })
  client.setQueryData(queryKeys.instance, {})
  client.setQueryData(queryKeys.projects(workspace.id), [])
  client.setQueryData(api.askKeys.preferences, { log_questions: false })
  vi.stubGlobal('fetch', async () => Response.json({ show_intro: false }))
  let finishSave!: (detail: ConversationDetail) => void
  const saved = new Promise<ConversationDetail>((resolve) => {
    finishSave = resolve
  })
  const recovery = vi.spyOn(api, 'getConversation').mockReturnValue(saved)
  const ask = vi.spyOn(stream, 'askStream').mockImplementation((_request, handlers, signal) => {
    handlers.onStart({ query: 'release', sources: [], conversation_id: 'c1', turn_id: 't1' })
    return new Promise((_resolve, reject) =>
      signal.addEventListener('abort', () => reject(signal.reason), { once: true }),
    )
  })
  const firstQuestion = 'What blocks the release?'
  const router = createMemoryRouter([{ path: '/w/:workspace/ask/*', element: <AskPage /> }], {
    initialEntries: ['/w/north/ask'],
  })
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <ShellPageContext.Provider
          value={{
            workspace,
            setTitle: () => {},
            topBarSlots: { actions: document.body, level: null, presence: null },
          }}
        >
          <RouterProvider router={router} />
        </ShellPageContext.Provider>
      </TooltipProvider>
    </QueryClientProvider>,
  )

  const composer = screen.getByRole('textbox', { name: 'Your question' })
  fireEvent.change(composer, { target: { value: firstQuestion } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  fireEvent.click(screen.getByRole('button', { name: 'Stop the answer' }))
  await waitFor(() => expect(recovery).toHaveBeenCalledOnce())

  fireEvent.click(screen.getByRole('button', { name: 'New question' }))
  const createdAt = '2026-11-22T10:00:00Z'
  await act(async () => {
    finishSave({
      id: 'c1',
      title: firstQuestion,
      workspace_id: workspace.id,
      project_id: null,
      created_at: createdAt,
      updated_at: createdAt,
      turns: [
        {
          id: 't1',
          conversation_id: 'c1',
          question: firstQuestion,
          created_at: createdAt,
          mode: 'answer',
          outcome: 'answered',
          stopped: true,
          answer: 'The release is blocked.',
          ceiling_limited: false,
          conversation_title: firstQuestion,
          feedback: null,
          logged_unanswered: false,
          model: null,
          model_level_rank: null,
          model_workspace_id: null,
          notice: null,
          proposals: [],
          query: 'release',
          retryable: false,
          sources: [],
          sources_unavailable: false,
          steps: [],
          withheld: false,
          workspaces_left_out: false,
          disagreements: [],
          people: null,
        },
      ],
    })
  })

  expect(router.state.location.pathname).toBe('/w/north/ask')
  const nextQuestion = 'Who owns the rollout?'
  fireEvent.change(composer, { target: { value: nextQuestion } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  const nextRequest = ask.mock.calls[1]?.[0]
  expect(nextRequest).toMatchObject({ question: nextQuestion, workspace_id: workspace.id })
  expect(nextRequest).not.toHaveProperty('conversation_id')
})

it.each([
  ['', true, {}],
  ['', false, { workspace_id: 'w1' }],
  ['?workspace=south&project=migration', true, { workspace_id: 'w2', project_id: 'p2' }],
] as const)(
  'asks every workspace by default, or any readable one without switching (%s, all: %s)',
  async (search, allWorkspaces, scope) => {
    await i18n.changeLanguage('en')
    const north = { id: 'w1', slug: 'north', name: 'North', kind: 'company', role: 'viewer' }
    const south = { id: 'w2', slug: 'south', name: 'South', kind: 'company', role: 'editor' }
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: Infinity } },
    })
    client.setQueryData(queryKeys.me, {
      user: { id: 'me', name: 'Ada' },
      workspaces: [north, south],
    })
    client.setQueryData(queryKeys.instance, {})
    client.setQueryData(queryKeys.projects('w1'), [])
    client.setQueryData(queryKeys.projects('w2'), [
      { id: 'p1', slug: 'general', name: 'General', workspace_id: 'w2', is_default: true },
      { id: 'p2', slug: 'migration', name: 'Migration', workspace_id: 'w2', is_default: false },
    ])
    client.setQueryData(api.askKeys.preferences, { log_questions: false })
    vi.stubGlobal('fetch', async () => Response.json({ show_intro: false }))
    const ask = vi.spyOn(stream, 'askStream').mockImplementation(() => new Promise(() => {}))
    const router = createMemoryRouter([{ path: '/w/:workspace/ask/*', element: <AskPage /> }], {
      initialEntries: [`/w/north/ask${search}`],
    })
    render(
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <ShellPageContext.Provider
            value={{
              workspace: north as Workspace,
              setTitle: () => {},
              topBarSlots: { actions: document.body, level: null, presence: null },
              allWorkspaces,
            }}
          >
            <RouterProvider router={router} />
          </ShellPageContext.Provider>
        </TooltipProvider>
      </QueryClientProvider>,
    )

    const composer = screen.getByRole('textbox', { name: 'Your question' })
    fireEvent.change(composer, { target: { value: 'Who owns the cutover?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
    await waitFor(() => expect(ask).toHaveBeenCalledOnce())
    const request = ask.mock.calls[0]![0]
    expect(request).toMatchObject(scope)
    if (!('workspace_id' in scope)) expect(request).not.toHaveProperty('workspace_id')
    expect(router.state.location.pathname).toBe('/w/north/ask')
  },
)

it('keeps a saved conversation in its own scope, never the default, when that is unknown', async () => {
  await i18n.changeLanguage('en')
  const north = { id: 'w1', slug: 'north', name: 'North', kind: 'company', role: 'viewer' }
  const south = { id: 'w2', slug: 'south', name: 'South', kind: 'company', role: 'admin' }
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  client.setQueryData(queryKeys.me, { user: { id: 'me', name: 'Ada' }, workspaces: [north, south] })
  client.setQueryData(queryKeys.instance, {})
  client.setQueryData(queryKeys.projects('w1'), [])
  client.setQueryData(queryKeys.projects('w2'), [])
  client.setQueryData(api.askKeys.preferences, { log_questions: true })
  client.setQueryData(api.askKeys.conversation('c1'), {
    id: 'c1',
    title: 'Cutover',
    workspace_id: 'w2',
    project_id: 'p-gone',
    created_at: '2026-11-22T10:00:00Z',
    updated_at: '2026-11-22T10:00:00Z',
    turns: [],
  })
  vi.stubGlobal('fetch', async () => Response.json([]))
  const router = createMemoryRouter([{ path: '/w/:workspace/ask/*', element: <AskPage /> }], {
    initialEntries: ['/w/north/ask/c1'],
  })
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <ShellPageContext.Provider
          value={{
            workspace: north as Workspace,
            setTitle: () => {},
            topBarSlots: { actions: document.body, level: null, presence: null },
            allWorkspaces: true,
          }}
        >
          <RouterProvider router={router} />
        </ShellPageContext.Provider>
      </TooltipProvider>
    </QueryClientProvider>,
  )

  const token = await screen.findByText('Scope unavailable')
  expect(token.closest('#ask-scope')).not.toBeNull()
  expect(screen.queryByText('All my workspaces')).toBeNull()
  // Its scope is not every workspace: agent mode is left to the server, not ruled out.
  expect(screen.getByRole('switch', { name: 'Agent' })).not.toHaveAttribute('aria-disabled')
  // A new question keeps asking for that scope, by ID, rather than taking the default.
  fireEvent.click(screen.getByRole('button', { name: 'New question' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/w/north/ask'))
  expect(router.state.location.search).toBe('?workspace_id=w2&project_id=p-gone')
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'The requested workspace or project is unavailable.',
  )
})

it('asks a handed question where the address says, even on a saved conversation page', async () => {
  await i18n.changeLanguage('en')
  const north = { id: 'w1', slug: 'north', name: 'North', kind: 'company', role: 'viewer' }
  const south = { id: 'w2', slug: 'south', name: 'South', kind: 'company', role: 'editor' }
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  client.setQueryData(queryKeys.me, { user: { id: 'me', name: 'Ada' }, workspaces: [north, south] })
  client.setQueryData(queryKeys.instance, {})
  client.setQueryData(queryKeys.projects('w1'), [])
  client.setQueryData(queryKeys.projects('w2'), [])
  client.setQueryData(api.askKeys.preferences, { log_questions: false })
  // The conversation never finishes loading.
  vi.spyOn(api, 'getConversation').mockReturnValue(new Promise(() => {}))
  vi.stubGlobal('fetch', () => new Promise(() => {}))
  const ask = vi.spyOn(stream, 'askStream').mockImplementation(() => new Promise(() => {}))
  const router = createMemoryRouter([{ path: '/w/:workspace/ask/*', element: <AskPage /> }], {
    initialEntries: ['/w/north/ask/c1?workspace=south&q=hello'],
  })
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <ShellPageContext.Provider
          value={{
            workspace: north as Workspace,
            setTitle: () => {},
            topBarSlots: { actions: document.body, level: null, presence: null },
            allWorkspaces: true,
          }}
        >
          <RouterProvider router={router} />
        </ShellPageContext.Provider>
      </TooltipProvider>
    </QueryClientProvider>,
  )

  await waitFor(() => expect(ask).toHaveBeenCalledOnce())
  expect(ask.mock.calls[0]![0]).toMatchObject({ question: 'hello', workspace_id: 'w2' })
})

const north = { id: 'w1', slug: 'north', name: 'North', kind: 'company', role: 'viewer' }
const south = { id: 'w2', slug: 'south', name: 'South', kind: 'company', role: 'editor' }

/** The ask screen of North, where North and South are read and South has two projects. */
function renderAsk(entry: string, setUp: (client: QueryClient) => void = () => {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  client.setQueryData(queryKeys.me, { user: { id: 'me', name: 'Ada' }, workspaces: [north, south] })
  client.setQueryData(queryKeys.instance, {})
  client.setQueryData(queryKeys.projects('w1'), [])
  client.setQueryData(queryKeys.projects('w2'), [
    { id: 'p1', slug: 'general', name: 'General', workspace_id: 'w2', is_default: true },
    { id: 'p2', slug: 'migration', name: 'Migration', workspace_id: 'w2', is_default: false },
  ])
  client.setQueryData(api.askKeys.preferences, { log_questions: false })
  setUp(client)
  const router = createMemoryRouter([{ path: '/w/:workspace/ask/*', element: <AskPage /> }], {
    initialEntries: [entry],
  })
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <ShellPageContext.Provider
          value={{
            workspace: north as Workspace,
            setTitle: () => {},
            topBarSlots: { actions: document.body, level: null, presence: null },
            allWorkspaces: true,
          }}
        >
          <RouterProvider router={router} />
        </ShellPageContext.Provider>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return { router, client }
}

it.each([
  '?scope=all&workspace=south&q=hello',
  '?project=&q=hello',
  '?workspace=south&project=gone&project_id=p2&q=hello',
])(
  'keeps a handed question as a draft when its scope is empty or contradictory (%s)',
  async (search) => {
    await i18n.changeLanguage('en')
    vi.stubGlobal('fetch', async () => Response.json({ show_intro: false }))
    const ask = vi.spyOn(stream, 'askStream').mockImplementation(() => new Promise(() => {}))
    renderAsk(`/w/north/ask${search}`)

    const composer = screen.getByRole('textbox', { name: 'Your question' })
    await waitFor(() => expect(composer).toHaveValue('hello'))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The requested workspace or project is unavailable.',
    )
    fireEvent.keyDown(composer, { key: 'Enter' })
    expect(ask).not.toHaveBeenCalled()
  },
)

it('moves a handed question for an unavailable scope out of a saved conversation', async () => {
  await i18n.changeLanguage('en')
  vi.stubGlobal('fetch', async () => Response.json([]))
  const ask = vi.spyOn(stream, 'askStream').mockImplementation(() => new Promise(() => {}))
  const { router } = renderAsk('/w/north/ask/c1?workspace=east&q=hello', (client) =>
    client.setQueryData(api.askKeys.conversation('c1'), {
      id: 'c1',
      title: 'Cutover',
      workspace_id: 'w1',
      project_id: null,
      created_at: '2026-11-22T10:00:00Z',
      updated_at: '2026-11-22T10:00:00Z',
      turns: [],
    }),
  )

  await waitFor(() => expect(router.state.location.pathname).toBe('/w/north/ask'))
  expect(router.state.location.search).toBe('?workspace=east')
  const composer = screen.getByRole('textbox', { name: 'Your question' })
  expect(composer).toHaveValue('hello')
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'The requested workspace or project is unavailable.',
  )
  fireEvent.keyDown(composer, { key: 'Enter' })
  expect(ask).not.toHaveBeenCalled()
})

it('keeps a new question where it was asked while it is answered, and when it is refused', async () => {
  await i18n.changeLanguage('en')
  vi.stubGlobal('fetch', async () => Response.json({ show_intro: false }))
  let refuse!: (error: Error) => void
  const ask = vi.spyOn(stream, 'askStream').mockImplementation(
    () =>
      new Promise((_resolve, reject) => {
        refuse = reject
      }),
  )
  const { router } = renderAsk('/w/north/ask?workspace=south')

  const composer = screen.getByRole('textbox', { name: 'Your question' })
  fireEvent.change(composer, { target: { value: 'Who owns the cutover?' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  await waitFor(() => expect(ask).toHaveBeenCalledOnce())
  expect(ask.mock.calls[0]![0]).toMatchObject({ workspace_id: 'w2' })

  // The address moves on while the answer is written: the token stays where it was asked.
  await act(() => router.navigate('/w/north/ask?workspace=north'))
  const token = document.getElementById('ask-scope')!
  expect(token.tagName).toBe('SPAN')
  expect(token).toHaveTextContent('South')

  await act(async () => refuse(new Error('refused')))
  await waitFor(() => expect(composer).toHaveValue('Who owns the cutover?'))
  expect(router.state.location.search).toBe('?workspace=south')
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  await waitFor(() => expect(ask).toHaveBeenCalledTimes(2))
  expect(ask.mock.calls[1]![0]).toMatchObject({ workspace_id: 'w2' })
})

it('asks a newly handed question where the address says, not where a broken one was', async () => {
  await i18n.changeLanguage('en')
  vi.stubGlobal('fetch', async () => Response.json({ show_intro: false }))
  const ask = vi.spyOn(stream, 'askStream').mockImplementation((_request, handlers) => {
    handlers.onStart({ query: 'cutover', sources: [], conversation_id: 'c1', turn_id: 't1' })
    return Promise.reject(new Error('broken'))
  })
  const { router } = renderAsk('/w/north/ask?workspace=south')

  const composer = screen.getByRole('textbox', { name: 'Your question' })
  fireEvent.change(composer, { target: { value: 'Who owns the cutover?' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  await waitFor(() => expect(ask).toHaveBeenCalledOnce())
  expect(ask.mock.calls[0]![0]).toMatchObject({ workspace_id: 'w2' })

  await act(() => router.navigate('/w/north/ask?workspace=north&q=hello'))
  await waitFor(() => expect(ask).toHaveBeenCalledTimes(2))
  expect(ask.mock.calls[1]![0]).toMatchObject({ question: 'hello', workspace_id: 'w1' })
})

it('chooses the mode of a handed question from what is known of its own workspace', async () => {
  await i18n.changeLanguage('en')
  vi.stubGlobal('fetch', async () => Response.json([]))
  const ask = vi.spyOn(stream, 'askStream').mockImplementation(() => new Promise(() => {}))
  renderAsk('/w/north/ask/c1?workspace=south&q=hello', (client) => {
    client.setQueryData(queryKeys.me, {
      user: { id: 'me', name: 'Ada' },
      workspaces: [{ ...north, role: 'admin' }, south],
    })
    // North's chat model takes no tools; nothing is known of South's.
    client.setQueryData(settingsKeys.models('w1'), [
      { slot: 'chat', model: 'plain', tools: false, configured: true },
    ])
    client.setQueryData(api.askKeys.conversation('c1'), {
      id: 'c1',
      title: 'Cutover',
      workspace_id: 'w1',
      project_id: null,
      created_at: '2026-11-22T10:00:00Z',
      updated_at: '2026-11-22T10:00:00Z',
      turns: [],
    })
  })

  await waitFor(() => expect(ask).toHaveBeenCalledOnce())
  expect(ask.mock.calls[0]![0]).toMatchObject({ question: 'hello', workspace_id: 'w2' })
  expect(ask.mock.calls[0]![0].mode).toBeUndefined()
})

it('reads the role in a pinned scope from the current membership', async () => {
  await i18n.changeLanguage('en')
  vi.stubGlobal('fetch', async () => Response.json([]))
  const ask = vi.spyOn(stream, 'askStream').mockImplementation((_request, handlers) => {
    handlers.onStart({ query: 'cutover', sources: [], conversation_id: 'c1', turn_id: 't1' })
    return Promise.reject(new Error('broken'))
  })
  const member = (role: string | null) => ({
    user: { id: 'me', name: 'Ada' },
    workspaces: role ? [north, { ...south, role }] : [north],
  })
  const { client, router } = renderAsk('/w/north/ask?workspace=south', (client) => {
    client.setQueryData(queryKeys.me, member('admin'))
    client.setQueryData(settingsKeys.models('w2'), [
      { slot: 'chat', model: 'plain', tools: false, configured: true },
    ])
  })

  const composer = screen.getByRole('textbox', { name: 'Your question' })
  fireEvent.change(composer, { target: { value: 'Who owns the cutover?' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  await waitFor(() => expect(ask).toHaveBeenCalledOnce())
  expect(ask.mock.calls[0]![0]).toMatchObject({ workspace_id: 'w2', mode: 'answer' })

  // No longer an admin: the model settings they read before say nothing any more.
  act(() => client.setQueryData(queryKeys.me, member('editor')))
  fireEvent.click(await screen.findByRole('button', { name: 'Ask again' }))
  await waitFor(() => expect(ask).toHaveBeenCalledTimes(2))
  expect(ask.mock.calls[1]![0]).toMatchObject({ workspace_id: 'w2' })
  expect(ask.mock.calls[1]![0].mode).toBeUndefined()

  // No longer a member: the turn is hidden and its question given back, never asked there
  // again; the address names the scope by ID, so another one can be chosen.
  act(() => client.setQueryData(queryKeys.me, member(null)))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'The requested workspace or project is unavailable.',
  )
  expect(screen.queryByRole('button', { name: 'Ask again' })).toBeNull()
  expect(composer).toHaveValue('Who owns the cutover?')
  expect(router.state.location.search).toBe('?workspace_id=w2')
  expect(document.getElementById('ask-scope')!.tagName).toBe('BUTTON')
  fireEvent.keyDown(composer, { key: 'Enter' })
  expect(ask).toHaveBeenCalledTimes(2)
})

it('hides a live answer and stops following it when access to its scope is lost', async () => {
  await i18n.changeLanguage('en')
  vi.stubGlobal('fetch', async () => Response.json([]))
  let streamSignal!: AbortSignal
  vi.spyOn(stream, 'askStream').mockImplementation((_request, handlers, signal) => {
    streamSignal = signal
    handlers.onStart({ query: 'cutover', sources: [], conversation_id: 'c1', turn_id: 't1' })
    handlers.onToken('South keeps the cutover plan.')
    return new Promise((_resolve, reject) =>
      signal.addEventListener('abort', () => reject(signal.reason), { once: true }),
    )
  })
  vi.spyOn(api, 'getConversation').mockReturnValue(new Promise(() => {}))
  const { client } = renderAsk('/w/north/ask?workspace=south')

  const composer = screen.getByRole('textbox', { name: 'Your question' })
  fireEvent.change(composer, { target: { value: 'Who owns the cutover?' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  expect(await screen.findByText('South keeps the cutover plan.')).toBeInTheDocument()

  act(() =>
    client.setQueryData(queryKeys.me, { user: { id: 'me', name: 'Ada' }, workspaces: [north] }),
  )
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'The requested workspace or project is unavailable.',
  )
  expect(screen.queryByText('South keeps the cutover plan.')).toBeNull()
  expect(streamSignal.aborted).toBe(true)
  expect(composer).toHaveValue('Who owns the cutover?')
})

it('holds a question handed while another is answered, and asks it once that one is done', async () => {
  await i18n.changeLanguage('en')
  vi.stubGlobal('fetch', async () => Response.json([]))
  let answer!: (turn: api.AskTurn) => void
  const ask = vi.spyOn(stream, 'askStream').mockImplementation(
    () =>
      new Promise((resolve) => {
        answer = resolve
      }),
  )
  const { router } = renderAsk('/w/north/ask?workspace=south')

  const composer = screen.getByRole('textbox', { name: 'Your question' })
  fireEvent.change(composer, { target: { value: 'Who owns the cutover?' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  await waitFor(() => expect(ask).toHaveBeenCalledOnce())

  // Handed for every workspace while South's answer is written: it waits, South stays.
  await act(() => router.navigate('/w/north/ask?scope=all&q=What%20changed%3F'))
  expect(router.state.location.search).toBe('?workspace=south')
  expect(document.getElementById('ask-scope')).toHaveTextContent('South')
  expect(screen.getByText('Who owns the cutover?')).toBeInTheDocument()
  expect(ask).toHaveBeenCalledOnce()

  const createdAt = '2026-11-22T10:00:00Z'
  await act(async () =>
    answer({
      id: 't1',
      conversation_id: 'c1',
      question: 'Who owns the cutover?',
      created_at: createdAt,
      mode: 'answer',
      outcome: 'answered',
      stopped: false,
      answer: 'Ada owns it.',
      ceiling_limited: false,
      conversation_title: 'Cutover',
      feedback: null,
      logged_unanswered: false,
      model: null,
      model_level_rank: null,
      model_workspace_id: null,
      notice: null,
      proposals: [],
      query: 'cutover',
      retryable: false,
      sources: [],
      sources_unavailable: false,
      steps: [],
      withheld: false,
      workspaces_left_out: false,
      disagreements: [],
      people: null,
    }),
  )
  await waitFor(() => expect(ask).toHaveBeenCalledTimes(2))
  const request = ask.mock.calls[1]![0]
  expect(request).toMatchObject({ question: 'What changed?' })
  expect(request).not.toHaveProperty('workspace_id')
  expect(request).not.toHaveProperty('conversation_id')
  expect(router.state.location.pathname).toBe('/w/north/ask')
})

/** A stream that starts with these sources, writes this text, and runs until stopped. */
function streamUntilStopped(text: string, sources: api.AskSource[] = []) {
  const signals: AbortSignal[] = []
  const ask = vi.spyOn(stream, 'askStream').mockImplementation((_request, handlers, signal) => {
    signals.push(signal)
    handlers.onStart({ query: 'cutover', sources, conversation_id: 'c1', turn_id: 't1' })
    handlers.onToken(text)
    return new Promise((_resolve, reject) =>
      signal.addEventListener('abort', () => reject(signal.reason), { once: true }),
    )
  })
  return { ask, signals }
}

const onlyNorth = { user: { id: 'me', name: 'Ada' }, workspaces: [north] }

it('hides a follow-up and stops it when access to its conversation is lost', async () => {
  await i18n.changeLanguage('en')
  vi.stubGlobal('fetch', async () => Response.json([]))
  vi.spyOn(api, 'getConversation').mockReturnValue(new Promise(() => {}))
  const { ask, signals } = streamUntilStopped('South keeps the cutover plan.')
  const { client } = renderAsk('/w/north/ask/c1', (client) =>
    client.setQueryData(api.askKeys.conversation('c1'), {
      id: 'c1',
      title: 'Cutover',
      workspace_id: 'w2',
      project_id: null,
      created_at: '2026-11-22T10:00:00Z',
      updated_at: '2026-11-22T10:00:00Z',
      turns: [],
    }),
  )

  const composer = screen.getByRole('textbox', { name: 'Your question' })
  fireEvent.change(composer, { target: { value: 'Who owns the cutover?' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  expect(await screen.findByText('South keeps the cutover plan.')).toBeInTheDocument()
  expect(ask.mock.calls[0]![0]).toMatchObject({ conversation_id: 'c1' })

  act(() => client.setQueryData(queryKeys.me, onlyNorth))
  await waitFor(() => expect(screen.queryByText('South keeps the cutover plan.')).toBeNull())
  expect(signals[0]!.aborted).toBe(true)
  expect(composer).toHaveValue('Who owns the cutover?')
  // Never asked again there while it is not read.
  fireEvent.keyDown(composer, { key: 'Enter' })
  expect(ask).toHaveBeenCalledOnce()
})

it('hides an answer of every workspace once a workspace its sources come from is lost', async () => {
  await i18n.changeLanguage('en')
  vi.stubGlobal('fetch', async () => Response.json([]))
  vi.spyOn(api, 'getConversation').mockReturnValue(new Promise(() => {}))
  const source = {
    number: 1,
    state: 'available',
    title: 'Cutover plan',
    excerpt: 'South keeps the cutover plan.',
    workspace_id: 'w2',
    project_id: 'p1',
    item_id: 'i1',
    chunk_id: null,
    conversation_id: null,
    kind: null,
    level_rank: null,
    occurred_at: null,
    origin: null,
    page_id: null,
    source_type: null,
    url: null,
    verification_state: null,
    verified: null,
    whiteboard_id: null,
  } as api.AskSource
  const { signals } = streamUntilStopped('Ada owns it [1].', [source])
  const { client, router } = renderAsk('/w/north/ask')

  const composer = screen.getByRole('textbox', { name: 'Your question' })
  fireEvent.change(composer, { target: { value: 'Who owns the cutover?' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  expect(await screen.findByText('Cutover plan')).toBeInTheDocument()

  act(() => client.setQueryData(queryKeys.me, onlyNorth))
  await waitFor(() => expect(screen.queryByText('Cutover plan')).toBeNull())
  expect(screen.queryByText(/Ada owns it/)).toBeNull()
  expect(signals[0]!.aborted).toBe(true)
  expect(composer).toHaveValue('Who owns the cutover?')
  expect(router.state.location.search).toBe('?scope=all')
})

/** A saved turn of conversation c1, as the server gives it once answered. */
function savedTurn(question: string, id = 't1'): api.AskTurn {
  const createdAt = '2026-11-22T10:00:00Z'
  return {
    id,
    conversation_id: 'c1',
    question,
    created_at: createdAt,
    mode: 'answer',
    outcome: 'answered',
    stopped: false,
    answer: 'Ada owns it.',
    ceiling_limited: false,
    conversation_title: 'Cutover',
    feedback: null,
    logged_unanswered: false,
    model: null,
    model_level_rank: null,
    model_workspace_id: null,
    notice: null,
    proposals: [],
    query: 'cutover',
    retryable: false,
    sources: [],
    sources_unavailable: false,
    steps: [],
    withheld: false,
    workspaces_left_out: false,
    disagreements: [],
    people: null,
  }
}

/** Every answer waits until the test gives it. */
function answeredOnDemand() {
  const answers: ((turn: api.AskTurn) => void)[] = []
  const signals: AbortSignal[] = []
  const ask = vi.spyOn(stream, 'askStream').mockImplementation(
    (_request, _handlers, signal) =>
      new Promise((resolve) => {
        signals.push(signal)
        answers.push(resolve)
      }),
  )
  return { ask, answers, signals }
}

it('holds a question handed during a follow-up, in its conversation, until it is answered', async () => {
  await i18n.changeLanguage('en')
  vi.stubGlobal('fetch', async () => Response.json([]))
  const { ask, answers, signals } = answeredOnDemand()
  const { router } = renderAsk('/w/north/ask/c1', (client) =>
    client.setQueryData(api.askKeys.conversation('c1'), {
      id: 'c1',
      title: 'Cutover',
      workspace_id: 'w2',
      project_id: null,
      created_at: '2026-11-22T10:00:00Z',
      updated_at: '2026-11-22T10:00:00Z',
      turns: [],
    }),
  )

  const composer = screen.getByRole('textbox', { name: 'Your question' })
  fireEvent.change(composer, { target: { value: 'Who owns the cutover?' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  await waitFor(() => expect(ask).toHaveBeenCalledOnce())
  expect(ask.mock.calls[0]![0]).toMatchObject({ conversation_id: 'c1' })

  // Handed from the palette: the follow-up goes on in its conversation.
  await act(() => router.navigate('/w/north/ask?scope=all&q=What%20changed%3F'))
  expect(router.state.location.pathname).toBe('/w/north/ask/c1')
  expect(signals[0]!.aborted).toBe(false)
  expect(screen.getByText('Who owns the cutover?')).toBeInTheDocument()

  await act(async () => answers[0]!(savedTurn('Who owns the cutover?')))
  await waitFor(() => expect(ask).toHaveBeenCalledTimes(2))
  const request = ask.mock.calls[1]![0]
  expect(request).toMatchObject({ question: 'What changed?' })
  expect(request).not.toHaveProperty('workspace_id')
  expect(request).not.toHaveProperty('conversation_id')
  expect(router.state.location.pathname).toBe('/w/north/ask')
})

it('holds a question handed for a project still loading, and asks it there once free', async () => {
  await i18n.changeLanguage('en')
  const east = { id: 'w3', slug: 'east', name: 'East', kind: 'company', role: 'editor' }
  let loadEast!: () => void
  const eastLoaded = new Promise<void>((resolve) => {
    loadEast = resolve
  })
  vi.stubGlobal('fetch', async (input: Request | string) => {
    const url = typeof input === 'string' ? input : input.url
    if (!url.includes('/workspaces/w3/projects')) return Response.json([])
    await eastLoaded
    return Response.json([
      { id: 'p3', slug: 'plan', name: 'Plan', workspace_id: 'w3', is_default: false },
    ])
  })
  const { ask, answers } = answeredOnDemand()
  const { router } = renderAsk('/w/north/ask?workspace=south', (client) =>
    client.setQueryData(queryKeys.me, {
      user: { id: 'me', name: 'Ada' },
      workspaces: [north, south, east],
    }),
  )

  const composer = screen.getByRole('textbox', { name: 'Your question' })
  fireEvent.change(composer, { target: { value: 'Who owns the cutover?' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  await waitFor(() => expect(ask).toHaveBeenCalledOnce())

  await act(() => router.navigate('/w/north/ask?workspace=east&project=plan&q=hello'))
  await act(async () => answers[0]!(savedTurn('Who owns the cutover?')))
  await waitFor(() => expect(router.state.location.search).toContain('q=hello'))
  expect(ask).toHaveBeenCalledOnce()

  await act(async () => loadEast())
  await waitFor(() => expect(ask).toHaveBeenCalledTimes(2))
  expect(ask.mock.calls[1]![0]).toMatchObject({
    question: 'hello',
    workspace_id: 'w3',
    project_id: 'p3',
  })
})

it('asks the same words handed again for another workspace', async () => {
  await i18n.changeLanguage('en')
  vi.stubGlobal('fetch', async () => Response.json([]))
  const { ask, answers } = answeredOnDemand()
  const { router } = renderAsk('/w/north/ask?workspace=south&q=hello')
  await waitFor(() => expect(ask).toHaveBeenCalledOnce())
  expect(ask.mock.calls[0]![0]).toMatchObject({ question: 'hello', workspace_id: 'w2' })

  await act(() => router.navigate('/w/north/ask?workspace=north&q=hello'))
  await act(async () => answers[0]!(savedTurn('hello')))
  await waitFor(() => expect(ask).toHaveBeenCalledTimes(2))
  expect(ask.mock.calls[1]![0]).toMatchObject({ question: 'hello', workspace_id: 'w1' })
})
