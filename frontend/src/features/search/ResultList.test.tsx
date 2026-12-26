import { render, screen } from '@testing-library/react'
import { createRef } from 'react'
import { MemoryRouter } from 'react-router'
import { expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import type { SearchHit } from './api'
import { ResultList } from './ResultList'

vi.mock('@/api/hooks', async (original) => ({
  ...(await original<typeof import('@/api/hooks')>()),
  useWorkspaces: () => [{ id: 'w1', kind: 'company' }],
  useLevels: () => ({ data: [] }),
}))
vi.mock('@/features/memories/api', () => ({ usePrefetchItem: () => () => {} }))
vi.mock('@/features/shell/WorkspaceContext', () => ({
  useCurrentWorkspace: () => ({ id: 'w1', kind: 'company' }),
}))

const fact = {
  item_id: 'f1',
  chunk_id: 'c1',
  kind: 'fact',
  workspace_id: 'w1',
  workspace_name: 'Acme',
  project_id: 'p1',
  project_name: 'General',
  title: null,
  url: null,
  page_id: null,
  whiteboard_id: null,
  source_type: 'manual',
  item_type: 'fact',
  level_rank: 0,
  private: false,
  author_name: null,
  occurred_at: '2026-11-30T10:00:00Z',
  origin: 'manual',
  verified: true,
  snippet: [
    { text: 'The app works **', match: false },
    { text: 'offline', match: true },
    { text: '**', match: false },
  ],
  score: 1,
  contradictions: [] as SearchHit['contradictions'],
} as SearchHit

it('titles a fact by its statement instead of calling it untitled', async () => {
  await i18n.changeLanguage('en')
  render(
    <MemoryRouter>
      <TooltipProvider>
        <ResultList
          hits={[fact]}
          words={['offline']}
          hrefFor={() => '/fact'}
          selectedId={null}
          showWorkspace={false}
          onOpen={() => {}}
          inputRef={createRef()}
          listRef={createRef()}
        />
      </TooltipProvider>
    </MemoryRouter>,
  )
  // Named once by its statement, without the Markdown the snippet strips.
  const link = screen.getByRole('link', { name: 'The app works offline' })
  expect(link).not.toHaveAttribute('aria-describedby')
  expect(screen.queryByText('Untitled')).toBeNull()
  // The statement shows once, with the searched word marked.
  expect(screen.getAllByText('offline', { selector: 'mark' })).toHaveLength(1)
})

it('reads a fact out where it is when there is no link to it', async () => {
  await i18n.changeLanguage('en')
  render(
    <MemoryRouter>
      <TooltipProvider>
        <ResultList
          hits={[fact]}
          words={['offline']}
          hrefFor={() => null}
          selectedId={null}
          showWorkspace={false}
          onOpen={() => {}}
          inputRef={createRef()}
          listRef={createRef()}
        />
      </TooltipProvider>
    </MemoryRouter>,
  )
  expect(screen.queryByRole('link')).toBeNull()
  const statement = screen.getByText('offline', { selector: 'mark' }).closest('[aria-hidden]')
  expect(statement).toBeNull()
})

it('names the older fact next to a newer hit, though the older one is on no page shown', async () => {
  await i18n.changeLanguage('en')
  const hrefFor = vi.fn((target: { item_id: string }) => `/fact/${target.item_id}`)
  render(
    <MemoryRouter>
      <TooltipProvider>
        <ResultList
          hits={[
            {
              ...fact,
              contradictions: [
                { item_id: 'f0', title: null, relation: 'contradict', newer: false },
              ],
            },
          ]}
          words={['offline']}
          hrefFor={hrefFor}
          selectedId={null}
          showWorkspace={false}
          onOpen={() => {}}
          inputRef={createRef()}
          listRef={createRef()}
        />
      </TooltipProvider>
    </MemoryRouter>,
  )
  expect(screen.getByText('An older fact said otherwise.')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'See the older fact' })).toHaveAttribute(
    'href',
    '/fact/f0',
  )
})

it('says only that another fact differs when it is not known which is later', async () => {
  await i18n.changeLanguage('en')
  render(
    <MemoryRouter>
      <TooltipProvider>
        <ResultList
          hits={[
            {
              ...fact,
              contradictions: [{ item_id: 'f3', title: null, relation: 'contradict', newer: null }],
            },
          ]}
          words={['offline']}
          hrefFor={() => '/fact/f3'}
          selectedId={null}
          showWorkspace={false}
          onOpen={() => {}}
          inputRef={createRef()}
          listRef={createRef()}
        />
      </TooltipProvider>
    </MemoryRouter>,
  )
  expect(screen.getByText('Another fact says otherwise.')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'See the other fact' })).toBeInTheDocument()
})

it('says a newer fact may update a hit, in the language of the person', async () => {
  await i18n.changeLanguage('it')
  render(
    <MemoryRouter>
      <TooltipProvider>
        <ResultList
          hits={[
            {
              ...fact,
              contradictions: [{ item_id: 'f2', title: null, relation: 'update', newer: true }],
            },
          ]}
          words={['offline']}
          hrefFor={() => null}
          selectedId={null}
          showWorkspace={false}
          onOpen={() => {}}
          inputRef={createRef()}
          listRef={createRef()}
        />
      </TooltipProvider>
    </MemoryRouter>,
  )
  expect(screen.getByText('Un fatto più recente potrebbe aggiornare questo.')).toBeInTheDocument()
  // Without a place to open it the other fact is told, not linked.
  expect(screen.queryByRole('link')).toBeNull()
  await i18n.changeLanguage('en')
})
