import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { MemoryRouter, useLocation, useNavigate } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import type { ShellPageValue } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { SearchPage } from './SearchPage'

vi.mock('@/api/hooks', () => ({
  isAdminRole: (role: string) => role === 'admin' || role === 'owner',
  useWorkspaces: () => [{ id: 'w1' }],
}))
const workspaceCrumb = vi.hoisted(() => vi.fn())
vi.mock('@/features/shell/WorkspaceContext', async () => ({
  ShellPageContext: (await import('react')).createContext(null),
  useCurrentWorkspace: () => ({ id: 'w1', slug: 'acme', name: 'Acme', role: 'member' }),
  usePageTitle: () => {},
  useWorkspaceCrumb: workspaceCrumb,
}))
vi.mock('@/features/shell/workspaceLabel', () => ({
  useWorkspaceLabel: () => (workspace: { name: string }) => workspace.name,
}))
const places = vi.hoisted(() => ({
  pending: false,
  workspaces: [] as unknown[],
  projects: [] as unknown[],
}))
vi.mock('@/features/ask/scope', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/ask/scope')>()),
  useScopePlaces: () => places,
}))
vi.mock('@/features/memories/MemoryDetail', () => ({ MemoryDetail: () => null }))
vi.mock('./links', () => ({ useTargetLinks: () => () => '/' }))
const searched = vi.hoisted(() => ({ queries: [] as unknown[], data: undefined as unknown }))
vi.mock('./api', () => ({
  useSearch: (query: unknown) => {
    searched.queries.push(query)
    return {
      data: searched.data,
      isFetching: false,
      isFetchingNextPage: false,
      isPlaceholderData: false,
      isError: false,
      hasNextPage: false,
      fetchNextPage: () => {},
      refetch: () => {},
    }
  },
}))

function Where() {
  const { search } = useLocation()
  const navigate = useNavigate()
  return (
    <>
      <output data-testid="url">{search}</output>
      <button type="button" onClick={() => void navigate(-1)}>
        Back
      </button>
    </>
  )
}

function renderPage(at: string | string[] = '/search', allWorkspaces = false) {
  render(
    <MemoryRouter initialEntries={typeof at === 'string' ? [at] : at}>
      <ShellPageContext.Provider value={{ allWorkspaces } as ShellPageValue}>
        <TooltipProvider>
          <SearchPage />
        </TooltipProvider>
      </ShellPageContext.Provider>
      <Where />
    </MemoryRouter>,
  )
  return screen.getByRole('searchbox') as HTMLInputElement
}

function typeAt(input: HTMLInputElement, value: string, caret: number) {
  fireEvent.change(input, { target: { value, selectionStart: caret, selectionEnd: caret } })
}

const url = () => new URLSearchParams(screen.getByTestId('url').textContent ?? '')

describe('search page operators', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('waits for the operator under the caret when text follows it', () => {
    const input = renderPage()
    typeAt(input, 'source:j okta', 8)
    act(() => void vi.advanceTimersByTime(200))
    expect(url().get('source')).toBeNull()
    expect(url().get('q')).toBe('source:j okta')
    typeAt(input, 'source:jira okta', 11)
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(url().get('source')).toBe('jira')
    expect(url().get('q')).toBe('okta')
  })

  it('offers the values of the operator being typed and applies the one chosen', () => {
    const input = renderPage()
    input.focus()
    typeAt(input, 'okta kind:', 10)
    const offered = screen.getByRole('list', { name: 'Complete the filter' })
    expect(
      within(offered)
        .getAllByRole('button')
        .map((chip) => chip.textContent),
    ).toEqual(['kind:page', 'kind:source', 'kind:fact'])
    typeAt(input, 'okta kind:f', 11)
    fireEvent.click(within(offered).getByRole('button', { name: 'kind:fact' }))
    expect(url().get('kind')).toBe('fact')
    expect(url().get('q')).toBe('okta')
    expect(input.value).toBe('okta')
    expect(screen.queryByRole('list', { name: 'Complete the filter' })).toBeNull()
  })

  it('keeps the caret in place when the pause removes an operator after it', () => {
    const input = renderPage()
    input.focus()
    typeAt(input, 'source:j okta kind:fact', 8)
    act(() => void vi.advanceTimersByTime(200))
    expect(url().get('kind')).toBe('fact')
    expect(input.value).toBe('source:j okta')
    expect(input.selectionStart).toBe(8)
  })

  it('shows the filter when only an operator was typed, by space or Enter', () => {
    const input = renderPage()
    typeAt(input, 'verified:yes ', 13)
    act(() => void vi.advanceTimersByTime(200))
    expect(url().get('verified')).toBe('1')
    expect(screen.getByRole('group', { name: 'Narrow the results' })).toBeInTheDocument()
  })

  it('shows the filter after Enter on an operator alone', () => {
    const input = renderPage()
    typeAt(input, 'verified:yes', 12)
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(url().get('verified')).toBe('1')
    expect(screen.getByRole('group', { name: 'Narrow the results' })).toBeInTheDocument()
  })

  it('keeps the space after a pasted operator so the next word stays apart', () => {
    const input = renderPage()
    input.focus()
    typeAt(input, 'okta kind:fact ', 15)
    act(() => void vi.advanceTimersByTime(200))
    expect(url().get('kind')).toBe('fact')
    expect(url().get('q')).toBe('okta')
    expect(input.value).toBe('okta ')
    expect(input.selectionStart).toBe(5)
  })

  it('keeps a filter chosen while an operator waits for the pause', () => {
    const input = renderPage('/search?q=okta')
    typeAt(input, 'okta kind:fact ', 15)
    fireEvent.click(screen.getByRole('button', { name: 'Verified' }))
    expect(url().get('verified')).toBe('1')
    act(() => void vi.advanceTimersByTime(200))
    expect(url().get('kind')).toBe('fact')
    expect(url().get('verified')).toBe('1')
  })

  it('reads the caret when the pause comes, not when the text changed', () => {
    const input = renderPage()
    input.focus()
    typeAt(input, 'okta source:jira ', 17)
    input.setSelectionRange(14, 14)
    act(() => void vi.advanceTimersByTime(200))
    expect(url().get('source')).toBeNull()
    expect(input.value).toBe('okta source:jira ')
    expect(input.selectionStart).toBe(14)
  })

  it('remembers a search with its typed operators so it replays them', () => {
    localStorage.clear()
    const input = renderPage()
    typeAt(input, 'okta kind:fact', 14)
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(url().get('kind')).toBe('fact')
    expect(JSON.parse(localStorage.getItem('syna.recentSearches.v2.w1') ?? '[]')).toEqual([
      'kind:fact okta',
    ])
  })

  it('drops the typing pause when Back brings another query into the field', () => {
    const input = renderPage(['/search?q=alpha', '/search?q=beta'])
    typeAt(input, 'gamma', 5)
    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(input.value).toBe('alpha')
    act(() => void vi.advanceTimersByTime(200))
    expect(url().get('q')).toBe('alpha')
    expect(input.value).toBe('alpha')
  })

  it('replays a recent search with its own filters only', () => {
    localStorage.setItem('syna.recentSearches.v2.w1', JSON.stringify(['kind:fact release']))
    const input = renderPage('/search?q=login&source=jira')
    fireEvent.keyDown(input, { key: 'Escape' })
    expect(url().get('source')).toBe('jira')
    fireEvent.click(screen.getByRole('button', { name: 'kind:fact release' }))
    expect(url().get('q')).toBe('release')
    expect(url().get('kind')).toBe('fact')
    expect(url().get('source')).toBeNull()
    expect(JSON.parse(localStorage.getItem('syna.recentSearches.v2.w1') ?? '[]')).toEqual([
      'kind:fact release',
    ])
  })
})

describe('where the search looks', () => {
  beforeEach(() => {
    places.pending = false
    places.workspaces = []
    places.projects = []
    searched.queries = []
    searched.data = undefined
  })

  it('names the scope and hands the question to Ask Syna there', () => {
    renderPage('/search?q=okta')
    expect(screen.getByRole('button', { name: 'Search in: Acme. Change' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Ask Syna about “okta”' })).toHaveAttribute(
      'href',
      '/w/acme/ask?q=okta&workspace=acme',
    )
    expect(searched.queries.at(-1)).toMatchObject({ q: 'okta', workspace_id: ['w1'] })
  })

  it('waits for a named project before handing the question over or searching', () => {
    places.pending = true
    renderPage('/search?q=okta&project=p9')
    expect(screen.queryByRole('link', { name: /Ask Syna about/ })).toBeNull()
    expect(searched.queries.every((query) => query === null)).toBe(true)
  })

  it('searches a project named alone together with its own workspace', () => {
    places.workspaces = [{ id: 'w2', slug: 'south', name: 'South', role: 'viewer' }]
    places.projects = [{ id: 'p2', slug: 'migration', name: 'Migration', workspace_id: 'w2' }]
    renderPage('/search?q=okta&project=p2')
    expect(searched.queries.at(-1)).toMatchObject({ workspace_id: ['w2'], project_id: ['p2'] })
  })

  it('keeps the words typed before the pause when a project is chosen', async () => {
    places.workspaces = [{ id: 'w2', slug: 'south', name: 'South', role: 'viewer' }]
    places.projects = [
      { id: 'p1', slug: 'general', name: 'General', workspace_id: 'w2' },
      { id: 'p2', slug: 'migration', name: 'Migration', workspace_id: 'w2' },
    ]
    const input = renderPage('/search?q=okta')
    vi.useFakeTimers()
    try {
      fireEvent.change(input, { target: { value: 'okta rollout' } })
      fireEvent.click(screen.getByRole('button', { name: 'Search in: Acme. Change' }))
      const filter = screen.getByRole('combobox', { name: 'Filter workspaces and projects' })
      fireEvent.change(filter, { target: { value: 'migr' } })
      fireEvent.keyDown(filter, { key: 'Enter' })
      expect(url().get('project')).toBe('p2')
      expect(url().get('q')).toBe('okta rollout')
      act(() => void vi.advanceTimersByTime(200))
      expect(url().get('project')).toBe('p2')
      expect(url().get('workspace')).toBe('w2')
      expect(url().get('q')).toBe('okta rollout')
    } finally {
      vi.useRealTimers()
    }
  })

  it.each([
    ['?q=okta&workspace=w2', paths.settings('south', 'models', 'ws.modelSearch')],
    ['?q=okta&workspace=w3', null],
    ['?q=okta&scope=all', null],
  ])('offers the model settings of the workspace searched to its admins (%s)', (search, href) => {
    places.workspaces = [
      { id: 'w2', slug: 'south', name: 'South', role: 'admin' },
      { id: 'w3', slug: 'east', name: 'East', role: 'viewer' },
    ]
    const facets = { kinds: [], source_types: [], projects: [], workspaces: [] }
    searched.data = { pages: [{ hits: [], mode: 'text', notice: 'provider_error', facets }] }
    renderPage(`/search${search}`)
    const link = screen.queryByRole('link', { name: 'Check the model settings' })
    if (href) expect(link).toHaveAttribute('href', href)
    else expect(link).toBeNull()
  })

  it.each([
    [false, 'workspace', 'w1'],
    [true, 'scope', 'all'],
  ] as const)(
    'writes the default scope into the address so a copied link keeps it (all: %s)',
    (allWorkspaces, name, value) => {
      renderPage('/search?q=okta', allWorkspaces)
      expect(url().get(name)).toBe(value)
      expect(url().get('q')).toBe('okta')
    },
  )

  it.each([
    ['?q=okta&scope=all', false],
    ['?q=okta&workspace=w1', true],
  ] as const)(
    'names the workspace in the breadcrumb only when it is searched (%s)',
    (search, shown) => {
      renderPage(`/search${search}`)
      expect(workspaceCrumb).toHaveBeenLastCalledWith(shown)
    },
  )

  it('says when the named workspace or project cannot be searched, and searches nothing', () => {
    renderPage('/search?q=okta&workspace=w9')
    expect(screen.getByRole('heading', { name: 'Scope unavailable' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Choose where to search' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Ask Syna about/ })).toBeNull()
    expect(searched.queries.at(-1)).toBeNull()
  })
})

describe('narrowing the results', () => {
  beforeEach(() => {
    places.pending = false
    places.workspaces = []
    places.projects = []
    searched.data = {
      pages: [
        {
          hits: [],
          mode: 'hybrid',
          notice: null,
          facets: {
            kinds: [
              { value: 'page', count: 2 },
              { value: 'fact', count: 1 },
            ],
            source_types: [{ value: 'jira', count: 1 }],
            projects: [],
            workspaces: [],
          },
        },
      ],
    }
  })

  it('offers the result types as tabs and no facet menus', () => {
    renderPage('/search?q=okta')
    const types = screen.getByRole('group', { name: 'Result type' })
    expect(within(types).getByRole('button', { name: 'All 3' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    for (const name of ['Kind', 'Source', 'Date']) {
      expect(screen.queryByRole('button', { name })).toBeNull()
    }
    fireEvent.click(within(types).getByRole('button', { name: 'Facts 1' }))
    expect(url().get('kind')).toBe('fact')
    expect(within(types).getByRole('button', { name: 'Facts' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })

  it('keeps a result type chosen before the pause, with the words typed', () => {
    const input = renderPage('/search?q=okta')
    vi.useFakeTimers()
    try {
      fireEvent.change(input, { target: { value: 'okta rollout' } })
      const types = screen.getByRole('group', { name: 'Result type' })
      fireEvent.click(within(types).getByRole('button', { name: 'Facts 1' }))
      expect(url().get('kind')).toBe('fact')
      expect(url().get('q')).toBe('okta rollout')
      act(() => void vi.advanceTimersByTime(200))
      expect(url().get('kind')).toBe('fact')
      expect(url().get('q')).toBe('okta rollout')
    } finally {
      vi.useRealTimers()
    }
  })

  it('keeps the filters of a link, shown while they narrow and removable', () => {
    renderPage('/search?q=okta&source=jira&date=month')
    const filters = screen.getByRole('group', { name: 'Narrow the results' })
    expect(filters).toHaveTextContent('Past month')
    fireEvent.click(within(filters).getAllByRole('button', { name: 'Remove filter' })[0]!)
    expect(url().get('source')).toBeNull()
    expect(url().get('date')).toBe('month')
  })
})
