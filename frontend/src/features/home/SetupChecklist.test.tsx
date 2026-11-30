import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { isDismissed } from './dismissal'
import { SetupChecklist } from './SetupChecklist'

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

const workspace = {
  id: 'studio',
  slug: 'studio',
  name: 'Studio',
  kind: 'company',
  role: 'owner',
} as Workspace

const project = { id: 'general', slug: 'general', name: 'General', is_default: true, role: 'owner' }

function mount(fetcher: (url: URL) => Response) {
  vi.stubGlobal('fetch', async (request: Request) => fetcher(new URL(request.url)))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace] })
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Toaster>
          <SetupChecklist workspace={workspace} />
        </Toaster>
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
    if (path.endsWith('/rules')) return Response.json({ external_processing_max_rank: null })
    if (path.endsWith('/models')) return Response.json([{ slot: 'chat', configured: true }])
    if (path.endsWith('/pages')) return Response.json([])
    return Response.json([])
  })
  try {
    expect(await screen.findByText("We couldn't check your progress.")).toBeVisible()
    fail = false
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('1 of 4 done')).toBeVisible()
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
    if (path.endsWith('/rules')) return Response.json({ external_processing_max_rank: null })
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
