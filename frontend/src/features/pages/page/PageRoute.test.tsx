import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import type { Project, Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import type { PageOut } from '../api'
import { PageRoute } from './PageRoute'

const { asked, workspace, project, page, passThrough, nothing } = vi.hoisted(() => ({
  // What went wrong while something was read again.
  asked: { projects: null as unknown, page: null as unknown, inApp: false },
  workspace: {
    id: 'w1',
    slug: 'lume',
    name: 'Studio Lume',
    kind: 'company',
    role: 'member',
  } as unknown as Workspace,
  project: {
    id: 'p1',
    workspace_id: 'w1',
    slug: 'ops',
    name: 'Operations',
    role: 'admin',
  } as unknown as Project,
  page: {
    id: 'page1',
    workspace_id: 'w1',
    project_id: 'p1',
    parent_id: null,
    node: 'page',
    kind: 'doc',
    title: 'Weekly notes',
    icon: null,
    cover: null,
    role: 'owner',
    level_rank: 10,
    private: false,
    full_width: false,
    show_backlinks: false,
    show_subpages: false,
    has_children: false,
    breadcrumbs: [],
    created_at: '2026-12-01T09:00:00Z',
    created_by_id: 'u1',
    updated_at: '2026-12-01T09:00:00Z',
    updated_by_id: 'u1',
    trashed_at: null,
    verification: null,
    version: 1,
    display_defaults: {},
    display_overrides: {},
  } as unknown as PageOut,
  passThrough: ({ children }: { children?: ReactNode }) => children,
  nothing: () => null,
}))

vi.mock('@/api/hooks', async (original) => ({
  ...(await original<typeof import('@/api/hooks')>()),
  useMe: () => ({ data: { user: { id: 'u1', name: 'Ada' } } }),
  useProjects: () => ({
    data: [project],
    isPending: false,
    isError: Boolean(asked.projects),
    error: asked.projects,
  }),
}))
vi.mock('@/lib/server', async (original) => ({
  ...(await original<typeof import('@/lib/server')>()),
  get inApp() {
    return asked.inApp
  },
}))
vi.mock('../api', async (original) => ({
  ...(await original<typeof import('../api')>()),
  usePage: () => ({
    data: page,
    isPending: false,
    isError: Boolean(asked.page),
    error: asked.page,
  }),
  useRestorePage: () => ({ mutate: vi.fn(), isPending: false }),
  useUpdatePage: () => ({ mutate: vi.fn(), isPending: false }),
}))
vi.mock('@/features/shell/WorkspaceContext', async (original) => ({
  ...(await original<typeof import('@/features/shell/WorkspaceContext')>()),
  TopBarSlot: passThrough,
  useCurrentWorkspace: () => workspace,
  usePageTitle: () => {},
}))
vi.mock('@/features/comments/CommentRail', () => ({
  CommentRail: nothing,
  CommentsColumn: passThrough,
}))
vi.mock('@/features/comments/CommentsButton', () => ({ CommentsButton: nothing }))
vi.mock('@/features/comments/CommentsContext', () => ({ CommentsProvider: passThrough }))
vi.mock('@/features/comments/CommentsPanel', () => ({ CommentsPanel: nothing }))
vi.mock('@/features/health/PageReviewLine', () => ({ PageReviewLine: nothing }))
vi.mock('@/features/home/progress', () => ({ useRecordProgress: () => {} }))
vi.mock('@/features/people/api', () => ({ useMembers: () => ({ data: [] }) }))
vi.mock('@/features/sharing/ShareControl', () => ({ ShareControl: nothing }))
vi.mock('@/features/sites/PagePublishButton', () => ({ PagePublishButton: nothing }))
vi.mock('@/features/embeds/EmbeddedList', () => ({ EmbeddedList: nothing }))
vi.mock('@/features/graph/ShowInGraph', () => ({ ShowInGraphItem: nothing }))
vi.mock('../usePageActions', () => ({ usePageActions: () => ({}) }))
vi.mock('../DuplicateItems', () => ({ DuplicateItems: nothing }))
vi.mock('../templates/galleryContext', () => ({ useOpenTemplateGallery: () => () => {} }))
vi.mock('./PageBody', () => ({ PageBody: nothing }))
vi.mock('./PageSections', () => ({ PageSections: nothing }))
vi.mock('./PageVerification', () => ({ PageVerification: passThrough }))
vi.mock('./PageDisplayMenu', () => ({ PageDisplayMenu: nothing }))
vi.mock('./SyncIndicator', () => ({ SyncIndicator: nothing }))
vi.mock('./LevelControl', () => ({ LevelControl: nothing }))
vi.mock('./TitleField', () => ({ TitleField: nothing }))

function open() {
  globalThis.fetch = (async () =>
    Response.json({ detail: 'not stubbed' }, { status: 404 })) as typeof fetch
  const router = createMemoryRouter(
    [{ path: '/w/:workspace/p/:project/pages/:pageId', Component: PageRoute }],
    { initialEntries: ['/w/lume/p/ops/pages/page1'] },
  )
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <TooltipProvider>
        <Toaster>
          <RouterProvider router={router} />
        </Toaster>
      </TooltipProvider>
    </QueryClientProvider>,
  )
}

function show() {
  open()
  return screen.getByRole('button', { name: 'Page actions' })
}

async function choose(item: string) {
  const user = userEvent.setup()
  const trigger = show()
  trigger.focus()
  await user.keyboard('{Enter}')
  screen.getByRole('menuitem', { name: item }).focus()
  await user.keyboard('{Enter}')
  return { user, trigger }
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

afterEach(() => {
  cleanup()
  Object.assign(asked, { projects: null, page: null, inApp: false })
})

describe('the page menu', () => {
  it('opens Ask for a redo in its note, and gives the focus back to the menu', async () => {
    const { user, trigger } = await choose('Ask for a redo')
    const dialog = await screen.findByRole('dialog', { name: 'Ask for a redo' })
    await waitFor(() => expect(screen.getByLabelText(/What needs to change/)).toHaveFocus())
    // The closing menu does not take the focus back once the dialog is open.
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(screen.getByLabelText(/What needs to change/)).toHaveFocus()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(dialog).not.toBeInTheDocument())
    await waitFor(() => expect(trigger).toHaveFocus())
  })

  it('gives the focus back to the menu when the icon picker it opened closes', async () => {
    const { user, trigger } = await choose('Add icon')
    await waitFor(() => expect(screen.getByRole('dialog', { name: 'Icon' })).toBeInTheDocument())
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(trigger).toHaveFocus())
  })
})

it.each(['page', 'projects'] as const)(
  'says that the %s could not be read again on the website, and leaves the page in the app',
  (what) => {
    asked[what] = new ApiError(503)
    open()
    expect(screen.getByRole('alert')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Page actions' })).toBeNull()
    cleanup()
    asked.inApp = true
    expect(show()).toBeInTheDocument()
  },
)
