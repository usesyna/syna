import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeAll, describe, expect, it } from 'vitest'
import type { Workspace } from '@/api/hooks'
import i18n from '@/i18n'
import { pageKeys } from '../api'
import type { PageNode, PageOut, WhiteboardNode } from '../api'
import { ChildPages } from './ChildPagesBlock'
import { ReferencesContext } from './references'
import type { ReferencesValue } from './references'

beforeAll(async () => {
  await i18n.changeLanguage('en')
})

const NOW = '2026-11-20T10:00:00Z'

const page = (over: Partial<PageNode>): PageNode => ({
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
  id: 'board',
  project_id: 'p1',
  parent_id: 'host',
  title: 'Sketch',
  icon: '🎨',
  level_rank: 0,
  has_children: false,
  has_preview: false,
  version: 0,
  updated_at: NOW,
}

function renderList(children: (PageNode | WhiteboardNode)[] | undefined) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  queryClient.setQueryData(pageKeys.page('host'), { id: 'host', project_id: 'p1' } as PageOut)
  if (children) queryClient.setQueryData(pageKeys.children('p1', 'host'), children)
  const value = {
    pageId: 'host',
    workspace: { id: 'w1', slug: 'acme' } as Workspace,
    canEdit: true,
    data: undefined,
  } as ReferencesValue
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <ReferencesContext.Provider value={value}>
          <ChildPages />
        </ReferencesContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('ChildPages', () => {
  it('lists the sub-pages and whiteboards as links, in the order of the tree', () => {
    renderList([
      page({ id: 'a', title: 'Plan', icon: '📌' }),
      board,
      page({ id: 'c', title: '', kind: 'database' }),
    ])
    const links = screen.getAllByRole('link')
    expect(links.map((link) => link.textContent)).toEqual(['📌Plan', '🎨Sketch', 'Untitled'])
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      '/w/acme/p/-/pages/a',
      '/w/acme/p/-/whiteboards/board',
      '/w/acme/p/-/pages/c',
    ])
    expect(screen.getByRole('navigation', { name: 'Sub-pages' })).toBeInTheDocument()
  })

  it('says there are none without counting what the reader cannot open', () => {
    renderList([])
    expect(screen.getByText('No sub-pages yet')).toBeInTheDocument()
    expect(screen.queryAllByRole('link')).toHaveLength(0)
  })

  it('waits for the list before saying anything about it', () => {
    renderList(undefined)
    expect(screen.queryByText('No sub-pages yet')).toBeNull()
    expect(screen.getByText('Loading the sub-pages')).toBeInTheDocument()
  })
})
