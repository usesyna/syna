import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import type { Schemas } from '@/api/client'
import { MoveDialog } from './MoveDialog'

const general = { id: 'p1', name: 'General', role: 'editor' } as Project
const lab = { id: 'p2', name: 'Lab', role: 'editor' } as Project
const workspace = { id: 'w1', kind: 'company' } as Workspace

const change: Schemas['ContentMoveChange'] = {
  from_project_id: general.id,
  to_project_id: lab.id,
  items: 1,
  gained_total: 0,
  gained_access: [],
  widening: false,
  files_staying: [
    { id: 'a1', name: 'shared.pdf', reason: 'used' },
    { id: 'a2', name: null, reason: 'used' },
    { id: 'a3', name: null, reason: 'widening' },
  ],
  site_offline: 'engineering',
}

vi.mock('@/api/hooks', () => ({
  useProjects: () => ({ data: [general, lab], isPending: false }),
  useLevels: () => ({ data: [] }),
}))

// The site of the project the page leaves: live, unless a test says it already is offline.
const site = vi.hoisted(() => ({
  publishedAt: '2026-11-30T10:00:00Z' as string | null,
  // Holds the answer back when a test wants to see the dialog before it comes, or to fail it.
  gate: null as Promise<void> | null,
  fails: false,
}))
vi.mock('@/features/sites/api', () => ({
  sitePath: (slug: string) => `/s/${slug}`,
  useProjectSite: (project?: string) =>
    useQuery({
      queryKey: ['project-site', project],
      queryFn: async () => {
        await site.gate
        if (site.fails) throw new Error('site unavailable')
        return { published_at: site.publishedAt }
      },
      enabled: !!project,
      retry: false,
    }),
}))

vi.mock('@/components/AudienceGain', () => ({ MoveAudience: () => null }))

vi.mock('@/features/whiteboards/api', () => ({
  previewWhiteboardMove: vi.fn(),
  useMoveWhiteboard: () => ({
    mutate: vi.fn(),
    reset: vi.fn(),
    isPending: false,
    isError: false,
    error: null,
  }),
}))

const movePage = vi.hoisted(() => vi.fn())
const resetMove = vi.hoisted(() => vi.fn())
vi.mock('../api', () => ({
  isPageNode: () => true,
  usePageChildren: () => ({ data: [], isPending: false, isError: false }),
  useMovePage: () => ({
    mutate: movePage,
    reset: resetMove,
    isPending: false,
    isError: false,
    error: null,
  }),
  // Across projects the files stay and, for the pages that hold the start page of the site,
  // the site goes offline; within one project, nothing.
  useMovePreview: (pageId: string, target: { projectId?: string } | null) =>
    target?.projectId
      ? {
          data: {
            move_change: change,
            site_offline: pageId === 'pg1' || pageId === 'parent' ? 'engineering' : null,
          },
          isPending: false,
        }
      : target
        ? { data: { move_change: null, site_offline: null }, isPending: false }
        : { isPending: false },
  siteOfflineOf: () => null,
  wideningOf: () => null,
}))

function renderDialog(page: Partial<Parameters<typeof MoveDialog>[0]['page']> = {}) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MoveDialog
        workspace={workspace}
        project={general}
        page={{
          id: 'pg1',
          title: 'Plan',
          parent_id: null,
          level_rank: 0,
          has_children: false,
          ...page,
        }}
        onClose={() => {}}
      />
    </QueryClientProvider>,
  )
}

describe('MoveDialog', () => {
  beforeEach(() => movePage.mockClear())

  it('counts the files that stay behind in a move to another project, without names', async () => {
    renderDialog()
    expect(screen.queryByText(/stay in General/)).toBeNull()

    await userEvent.click(screen.getByText('Top level of Lab'))

    const note = await screen.findByText(/2 files stay in General/)
    // Each group says its own reason, never both.
    expect(note).toHaveTextContent(
      '2 files stay in General because pages or sources outside this move use them. ' +
        '1 file stays in General because moving it would show it to more people.',
    )
    // The mover may not be able to open every one of them: none is named.
    expect(note).not.toHaveTextContent('shared.pdf')
    // Only the list of destinations scrolls: what the move brings stays in view below it.
    const list = screen.getByRole('radiogroup', { name: 'Destination' })
    expect(list).toHaveClass('overflow-y-auto')
    expect(list.parentElement).not.toHaveClass('overflow-y-auto')
    expect(list).not.toContainElement(note)
    expect(screen.getByText(/start page of the published site \/s\/engineering/)).toBeVisible()
    // The move says the person saw it, so the server lets the site go offline.
    await userEvent.click(screen.getByRole('button', { name: 'Move here' }))
    expect(movePage).toHaveBeenCalledWith(
      expect.objectContaining({ confirmSiteOffline: true }),
      expect.anything(),
    )
  })

  it('has the toast offering Undo say where the page went', async () => {
    renderDialog()
    await userEvent.click(screen.getByText('Top level of Lab'))
    await userEvent.click(screen.getByRole('button', { name: 'Move here' }))
    expect(movePage).toHaveBeenCalledWith(
      expect.objectContaining({ toast: '“Plan” moved to Lab' }),
      expect.anything(),
    )
  })

  it('warns that a page moving with its parent takes the start page of the site along', async () => {
    renderDialog({ id: 'parent', title: 'Parent', has_children: true })
    await userEvent.click(screen.getByText('Top level of Lab'))
    expect(
      await screen.findByText(/start page of the published site \/s\/engineering.*goes offline/),
    ).toBeVisible()
    expect(screen.queryByText(/is offline now/)).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Move here' }))
    expect(movePage).toHaveBeenCalledTimes(1)
    expect(movePage).toHaveBeenCalledWith(
      expect.objectContaining({ pageId: 'parent', confirmSiteOffline: true }),
      expect.anything(),
    )
  })

  it('words the warning for a site that is offline already', async () => {
    site.publishedAt = null
    try {
      renderDialog()
      await userEvent.click(screen.getByText('Top level of Lab'))
      expect(await screen.findByText(/start page of the site \/s\/engineering/)).toHaveTextContent(
        'The site is offline now and stays offline until it is published again.',
      )
      expect(screen.queryByText(/published site/)).toBeNull()
      await userEvent.click(screen.getByRole('button', { name: 'Move here' }))
      expect(movePage).toHaveBeenCalledTimes(1)
      expect(movePage).toHaveBeenCalledWith(
        expect.objectContaining({ confirmSiteOffline: true }),
        expect.anything(),
      )
    } finally {
      site.publishedAt = '2026-11-30T10:00:00Z'
    }
  })

  it('claims neither a live nor an offline site while its state is unknown', async () => {
    let answer = () => {}
    site.gate = new Promise((resolve) => (answer = resolve))
    site.publishedAt = null
    try {
      renderDialog()
      await userEvent.click(screen.getByText('Top level of Lab'))
      expect(await screen.findByText(/If the site is published, it goes offline/)).toBeVisible()
      expect(screen.queryByText(/published site/)).toBeNull()
      expect(screen.queryByText(/is offline now/)).toBeNull()
      answer()
      expect(await screen.findByText(/The site is offline now/)).toBeVisible()
      expect(screen.queryByText(/If the site is published/)).toBeNull()
    } finally {
      site.gate = null
      site.publishedAt = '2026-11-30T10:00:00Z'
    }
  })

  it('keeps the neutral wording when the state of the site cannot be read', async () => {
    site.fails = true
    try {
      renderDialog()
      await userEvent.click(screen.getByText('Top level of Lab'))
      expect(await screen.findByText(/If the site is published/)).toBeVisible()
      // Let the failed read settle: the wording stays.
      await new Promise((resolve) => setTimeout(resolve, 20))
      expect(screen.getByText(/If the site is published/)).toBeVisible()
      expect(screen.queryByText(/published site/)).toBeNull()
    } finally {
      site.fails = false
    }
  })

  it('says what goes along to another project when every file moves', async () => {
    const staying = change.files_staying
    change.files_staying = []
    try {
      renderDialog()
      expect(screen.queryByText(/Files these pages show/)).toBeNull()
      await userEvent.click(screen.getByText('Top level of Lab'))
      expect(
        await screen.findByText(
          'Files these pages show go to Lab with them, together with their sources, the facts drawn from them and the evidence of those facts.',
        ),
      ).toBeVisible()
      expect(screen.queryByText(/stay in General/)).toBeNull()
    } finally {
      change.files_staying = staying
    }
  })

  it('says nothing about files within the same project', async () => {
    renderDialog()
    await userEvent.click(screen.getByText('Top level of General'))
    expect(screen.queryByText(/stay in General/)).toBeNull()
    expect(screen.queryByText(/Files these pages show/)).toBeNull()
    expect(screen.queryByText(/published site/)).toBeNull()
  })

  it('forgets a refusal about one destination when another is chosen', async () => {
    renderDialog()
    resetMove.mockClear()
    await userEvent.click(screen.getByText('Top level of Lab'))
    expect(resetMove).toHaveBeenCalled()
  })
})
