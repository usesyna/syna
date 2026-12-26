import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import type { AskSource } from './api'
import { highestSource, Sources } from './Sources'

vi.mock('@/api/hooks', () => ({
  useLevels: () => ({
    data: [
      { rank: 10, name: 'Internal', color: '#2563eb' },
      { rank: 20, name: 'Restricted', color: '#d97706' },
      { rank: 30, name: 'Confidential', color: '#dc2626' },
    ],
  }),
}))

vi.mock('./sourceLinks', async (original) => ({
  ...(await original<typeof import('./sourceLinks')>()),
  useSourceTargets: () => ({
    target: () => ({ kind: 'panel', itemId: 'item' }),
    place: () => 'Atlas',
    shareLink: () => null,
    isPersonal: () => false,
  }),
}))

function source(number: number, title: string, level_rank: number): AskSource {
  return {
    state: 'available',
    number,
    title,
    level_rank,
    workspace_id: 'w1',
    project_id: 'p1',
    item_id: `item-${number}`,
    kind: 'page',
    excerpt: `Excerpt of ${title}`,
    source_type: null,
    occurred_at: null,
    dated_at: null,
    url: null,
  } as AskSource
}

describe('the date of a source', () => {
  const dated = (dated_at: string | null) => ({
    ...source(1, 'Release plan', 10),
    occurred_at: '2026-05-12T12:00:00Z',
    dated_at,
  })

  it('is when it last changed where it comes from', () => {
    view({ sources: [dated('2026-06-03T12:00:00Z')] })
    expect(screen.getByText(/Jun 3, 2026|3 Jun 2026/)).toBeInTheDocument()
    expect(screen.queryByText(/in Syna since/)).not.toBeInTheDocument()
  })

  it('is said to be that of the import when the source has none', () => {
    view({ sources: [dated(null)] })
    expect(screen.getByText(/in Syna since .*May.* 2026/)).toBeInTheDocument()
  })
})

const sources = [
  source(1, 'Release plan', 10),
  source(2, 'Security review', 30),
  source(3, 'Release channel', 20),
]

function view(props: Partial<Parameters<typeof Sources>[0]> = {}) {
  const onOpen = vi.fn()
  render(
    <MemoryRouter>
      <Sources
        turnKey="t1"
        sources={sources}
        unavailable
        active={null}
        onActive={vi.fn()}
        onOpen={onOpen}
        {...props}
      />
    </MemoryRouter>,
  )
  return { onOpen }
}

describe('Sources', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })

  it('counts readable sources and shows one notice for unavailable sources', () => {
    view()
    const region = screen.getByRole('region', { name: 'Sources' })
    const toggle = screen.getByRole('button', { name: '3 sources' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(region).toHaveTextContent('up to')
    expect(region).toHaveTextContent('Confidential')
    expect(screen.getAllByText('Some sources are no longer available')).toHaveLength(1)
    // Folded: the rows are there for the citations to point at, but not shown.
    expect(screen.queryByRole('button', { name: 'Release plan' })).toBeNull()
    expect(document.getElementById('t1-source-1')).not.toBeNull()
  })

  it('marks each available verification state', () => {
    view({
      defaultOpen: true,
      sources: [
        { ...sources[0]!, verification_state: 'verified' },
        { ...sources[1]!, verification_state: 'expired' },
        { ...sources[2]!, verification_state: 'unverified' },
      ],
    })
    expect(screen.getByText('Verified', { exact: true })).toBeVisible()
    expect(screen.getByText('Expired', { exact: true })).toBeVisible()
    expect(screen.getByText('Unverified', { exact: true })).toBeVisible()
  })

  it('cites a flagged summary as possibly outdated, with the source it was derived from', () => {
    const { onOpen } = view({
      defaultOpen: true,
      sources: [
        {
          ...sources[0]!,
          verification_state: 'verified',
          possibly_stale: true,
          derived_from: [
            {
              item_id: 'census',
              kind: 'source',
              workspace_id: 'w1',
              project_id: 'p1',
              title: 'Falcon census',
              source_type: 'manual',
              item_type: 'note',
              url: null,
              page_id: null,
              whiteboard_id: null,
            },
          ],
        },
      ],
    })
    expect(screen.getByText('Unverified, may be outdated')).toBeVisible()
    expect(screen.queryByText('Verified', { exact: true })).toBeNull()
    expect(screen.getByText('Derived from')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Falcon census' }))
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ item_id: 'census' }))
  })

  it('opens the list, where a row opens its source', () => {
    const { onOpen } = view()
    fireEvent.click(screen.getByRole('button', { name: /3 sources/ }))
    expect(screen.getByRole('button', { name: /3 sources/ })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
    expect(screen.getAllByRole('listitem')).toHaveLength(3)
    expect(screen.getAllByText('Some sources are no longer available')).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'Release plan' }))
    expect(onOpen).toHaveBeenCalledWith(sources[0])
    // The excerpt belongs to passages, not to the sources of an answer.
    expect(screen.queryByText('Excerpt of Release plan')).toBeNull()
  })

  it('starts open with the excerpts when the passages are the answer', () => {
    view({ passages: true, title: 'Best matching passages' })
    expect(screen.getByRole('region', { name: 'Best matching passages' })).toBeInTheDocument()
    expect(screen.getByText('Excerpt of Release plan')).toBeVisible()
  })

  it('shows an unnumbered notice when none of the saved sources are available', () => {
    view({ sources: [] })
    expect(screen.getByText('Some sources are no longer available')).toBeVisible()
    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.queryAllByRole('listitem')).toHaveLength(0)
  })

  it('says the level only when a source shows one', () => {
    expect(highestSource(sources, () => false)?.number).toBe(2)
    expect(highestSource(sources, () => true)).toBeNull()
    expect(highestSource([{ ...sources[0]!, level_rank: null }], () => false)).toBeNull()
  })
})
