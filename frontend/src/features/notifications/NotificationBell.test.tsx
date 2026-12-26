import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { useRealtime } from '@/api/RealtimeProvider'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { NotificationBell } from './NotificationBell'
import type { CentreItem } from './api'

vi.mock('@/api/RealtimeProvider', () => ({ useRealtime: vi.fn() }))
vi.mock('@/features/conversations/people', () => ({
  usePeopleDirectory: () => ({ bot: () => undefined }),
}))

const workspace: Workspace = {
  id: 'workspace',
  name: 'Acme',
  slug: 'acme',
  role: 'viewer',
  kind: 'company',
  clearance_rank: 0,
  time_zone: 'Europe/Rome',
  icon: null,
  is_sample: false,
  calls: 'off',
  call_room_host: null,
  index_direct_messages: null,
  guests: null,
  duties: [],
  role_needed: {},
  page_display: { full_width: false, show_subpages: true, show_backlinks: true, page_layout: null },
}

const source = { type: 'claude_code_task_report', id: 'report' }
const alert: CentreItem = {
  id: 'alert',
  workspace_id: workspace.id,
  actor_id: null,
  created_at: '2026-11-21T12:00:00Z',
  read_at: null,
  kind: 'claude_code_tasks',
  count: null,
  mentions: 0,
  places: [],
  excerpt: null,
  ending: null,
  place: 'Task tracker',
  path: '/acme/general/pages/tracker',
  source,
  target: source,
  thread_id: null,
}

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
  vi.unstubAllGlobals()
})

it.each(['notification.invalidated', 'access.changed'])(
  'refreshes the open list and the badge when %s arrives',
  async (type) => {
    let visible = true
    vi.stubGlobal('fetch', async (request: Request) => {
      switch (new URL(request.url).pathname) {
        case '/api/v1/auth/me':
          return Response.json({ workspaces: [workspace] })
        case '/api/v1/notifications':
          return Response.json({
            items: visible ? [alert] : [],
            has_more: false,
            unread_count: Number(visible),
          })
        case '/api/v1/notifications/counts':
          return Response.json({
            total: Number(visible),
            workspaces: visible ? [{ workspace_id: workspace.id, unread: 1 }] : [],
          })
        default:
          throw new Error(`Unexpected request: ${request.url}`)
      }
    })
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <TooltipProvider>
            <NotificationBell workspace={workspace} />
          </TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const bell = await screen.findByRole('button', { name: 'Notifications, 1 unread' })
    await userEvent.click(bell)
    expect(await screen.findByText(/Task tracker/)).toBeInTheDocument()

    visible = false
    const subscription = vi.mocked(useRealtime).mock.calls.find(([event]) => event === type)
    expect(subscription).toBeDefined()
    act(() => subscription?.[1]({}, { type, data: {}, seq: null, at: '', workspace_id: null }))

    expect(await screen.findByText('Nothing yet')).toBeInTheDocument()
    expect(screen.queryByText(/Task tracker/)).toBeNull()
    await waitFor(() => expect(bell).toHaveAccessibleName('Notifications'))
  },
)
