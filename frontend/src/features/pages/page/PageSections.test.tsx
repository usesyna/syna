import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import i18n from '@/i18n'
import { pageKeys } from '../api'
import type { PageNode, PageOut, WhiteboardNode } from '../api'
import type { Backlink } from '../Backlinks'
import { PageSections } from './PageSections'

const NOW = '2026-11-20T10:00:00Z'
const workspace = { id: 'w1', slug: 'acme', name: 'Acme', role: 'editor' } as Workspace
const project = { id: 'p1', slug: 'general', name: 'Handbook', is_default: false }

const host = (over: Partial<PageOut> = {}) =>
  ({
    id: 'host',
    project_id: 'p1',
    show_subpages: true,
    show_backlinks: true,
    ...over,
  }) as PageOut

const child = (over: Partial<PageNode>): PageNode => ({
  private: false,
  node: 'page',
  id: 'child',
  project_id: 'p1',
  parent_id: 'host',
  kind: 'doc',
  title: 'Child',
  icon: null,
  level_rank: 0,
  has_children: false,
  updated_at: NOW,
  ...over,
})

const board: WhiteboardNode = {
  node: 'whiteboard',
  icon: '🎨',
  id: 'board',
  project_id: 'p1',
  parent_id: 'host',
  title: 'Sketch',
  level_rank: 0,
  has_children: false,
  has_preview: false,
  version: 0,
  updated_at: NOW,
}

const linker: Backlink = {
  id: 'linker',
  project_id: 'p1',
  kind: 'doc',
  title: 'Roadmap',
  icon: null,
  level_rank: 0,
  updated_at: NOW,
}

function setup(
  page: PageOut,
  { children, backlinks }: { children?: (PageNode | WhiteboardNode)[]; backlinks?: Backlink[] },
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, { user: { id: 'u1' }, workspaces: [workspace] })
  client.setQueryData(queryKeys.projects('w1'), [project])
  if (children) client.setQueryData(pageKeys.children('p1', 'host'), children)
  if (backlinks) client.setQueryData(['pages', 'backlinks', 'host'], backlinks)
  const view = (current: PageOut) => (
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <PageSections workspace={workspace} page={current} />
      </MemoryRouter>
    </QueryClientProvider>
  )
  const utils = render(view(page))
  return { ...utils, rerenderPage: (next: PageOut) => utils.rerender(view(next)) }
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

afterEach(() => {
  localStorage.clear()
})

describe('the sections under a page', () => {
  it('lists the sub-pages and whiteboards the reader can open, above the pages that link here', () => {
    setup(host({ show_subpages: undefined, show_backlinks: undefined }), {
      children: [child({ id: 'a', title: 'Plan', icon: '📌' }), board],
      backlinks: [linker],
    })
    const headings = screen.getAllByRole('heading', { level: 2 })
    expect(headings.map((heading) => heading.textContent)).toEqual(['Sub-pages2', 'Linked from1'])

    const section = screen.getByRole('region', { name: 'Sub-pages2' })
    const links = within(section).getAllByRole('link')
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      '/w/acme/p/general/pages/a',
      '/w/acme/p/general/whiteboards/board',
    ])
    // The same lines as the pages that link here: title, the place and when it changed.
    expect(links[0]).toHaveTextContent('Plan')
    expect(links[0]).toHaveTextContent('Handbook')
    expect(links[1]).toHaveTextContent('Sketch')
    expect(links[1]).toHaveTextContent('🎨')
  })

  it('counts only what the list holds, without telling about what is hidden', () => {
    setup(host(), { children: [child({ id: 'a' }), child({ id: 'b', title: '' })], backlinks: [] })
    expect(screen.getByRole('button', { name: /Sub-pages/ })).toHaveTextContent('2')
    expect(screen.getByRole('link', { name: /Untitled/ })).toBeInTheDocument()
  })

  it('shows the rows of a large database fifty at a time', async () => {
    const children = Array.from({ length: 120 }, (_, index) =>
      child({ id: `r${index}`, title: `Row ${index}` }),
    )
    setup(host(), { children, backlinks: [] })
    expect(screen.getByRole('button', { name: /Sub-pages/ })).toHaveTextContent('120')
    expect(screen.getAllByRole('link')).toHaveLength(50)
    await userEvent.click(screen.getByRole('button', { name: 'Show more (70 remaining)' }))
    await userEvent.click(screen.getByRole('button', { name: 'Show more (20 remaining)' }))
    expect(screen.getAllByRole('link')).toHaveLength(120)
    expect(screen.queryByRole('button', { name: /Show more/ })).toBeNull()
  })

  it('renders a section with nothing to show as nothing at all', () => {
    const { container } = setup(host(), { children: [], backlinks: [] })
    expect(screen.queryByRole('heading')).toBeNull()
    expect(container.querySelector('section')).toBeNull()
    // Nothing is left to take room under the text either.
    expect(container.querySelector('div > div')).toBeEmptyDOMElement()
  })

  it('shows a section only when the page is set to show it', () => {
    const { rerenderPage } = setup(host({ show_subpages: false }), {
      children: [child({})],
      backlinks: [linker],
    })
    expect(screen.queryByRole('button', { name: /Sub-pages/ })).toBeNull()
    expect(screen.getByRole('button', { name: /Linked from/ })).toBeInTheDocument()

    rerenderPage(host({ show_subpages: true, show_backlinks: false }))
    expect(screen.getByRole('button', { name: /Sub-pages/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Linked from/ })).toBeNull()

    rerenderPage(host({ show_subpages: false, show_backlinks: false }))
    expect(screen.queryByRole('heading')).toBeNull()
  })

  it('speaks Italian', async () => {
    await i18n.changeLanguage('it')
    setup(host(), { children: [child({})], backlinks: [linker] })
    expect(screen.getByRole('button', { name: /Sottopagine/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Collegata da/ })).toBeInTheDocument()
  })
})

describe('folding a section', () => {
  it('is a button that says whether the list is open and hides it, for this person', async () => {
    const user = userEvent.setup()
    setup(host(), { children: [child({ title: 'Plan' })], backlinks: [linker] })
    const toggle = screen.getByRole('button', { name: /Sub-pages/ })
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('link', { name: /Plan/ })).toBeVisible()

    await user.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('link', { name: /Plan/ })).toBeNull()
    expect(localStorage.getItem('syna.subpagesCollapsed.u1')).toBe('1')
    // The other list keeps its own fold.
    expect(screen.getByRole('button', { name: /Linked from/ })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
    expect(localStorage.getItem('syna.backlinksCollapsed.u1')).toBeNull()

    await user.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(localStorage.getItem('syna.subpagesCollapsed.u1')).toBeNull()
  })

  it('stays as the person left it on the next page', () => {
    localStorage.setItem('syna.subpagesCollapsed.u1', '1')
    setup(host(), { children: [child({ title: 'Plan' })], backlinks: [linker] })
    expect(screen.getByRole('button', { name: /Sub-pages/ })).toHaveAttribute(
      'aria-expanded',
      'false',
    )
    expect(screen.queryByRole('link', { name: /Plan/ })).toBeNull()
    expect(screen.getByRole('button', { name: /Linked from/ })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })

  it('folds the linked from list on its own', async () => {
    const user = userEvent.setup()
    setup(host(), { children: [child({ title: 'Plan' })], backlinks: [linker] })
    await user.click(screen.getByRole('button', { name: /Linked from/ }))
    expect(localStorage.getItem('syna.backlinksCollapsed.u1')).toBe('1')
    expect(localStorage.getItem('syna.subpagesCollapsed.u1')).toBeNull()
    expect(screen.getByRole('link', { name: /Plan/ })).toBeVisible()
    expect(screen.queryByRole('link', { name: /Roadmap/ })).toBeNull()
  })

  it('works the same under a database row opened as a page', () => {
    const { rerenderPage } = setup(host({ kind: 'row' }), {
      children: [child({ title: 'Repro steps' })],
      backlinks: [],
    })
    expect(screen.getByRole('region', { name: 'Sub-pages1' })).toHaveTextContent('Repro steps')

    rerenderPage(host({ kind: 'row', show_subpages: false }))
    expect(screen.queryByRole('heading')).toBeNull()
  })

  it('shows nothing under a row without sub-pages', () => {
    setup(host({ kind: 'row' }), { children: [], backlinks: [] })
    expect(screen.queryByRole('heading')).toBeNull()
  })
})
