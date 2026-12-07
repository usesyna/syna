import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { releaseEarlyTyping } from '../page/earlyTyping'
import { afterEach, expect, it, vi } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { DragEvent } from 'react'
import { ProjectPageTree, startDragging, stopDragging } from './ProjectPageTree'

const workspace = { id: 'workspace', slug: 'acme', name: 'Acme' } as Workspace
const project = { id: 'project', slug: 'general', name: 'General', role: 'editor' } as Project
const parent = {
  node: 'page',
  kind: 'doc',
  id: 'parent',
  title: 'Parent',
  project_id: 'project',
  private: false,
  parent_id: null,
  level_rank: 0,
  icon: null,
  has_children: false,
}

afterEach(() => {
  cleanup()
  // A page created here opens nowhere: its title never takes the keys held for it.
  releaseEarlyTyping()
  vi.unstubAllGlobals()
})

it.each([null, 'parent'])('creates an HTML page in the tree under %s', async (parentId) => {
  const create = vi.fn()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      if (request.method === 'POST') {
        const body: unknown = await request.json()
        create(body)
        return Response.json(
          { ...parent, id: 'html', kind: 'html', parent_id: parentId },
          { status: 201 },
        )
      }
      return Response.json(new URL(request.url).pathname.endsWith('/pages') ? [parent] : [])
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <MemoryRouter>
          <ProjectPageTree workspace={workspace} project={project} pathname="/w/acme/p/general" />
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  await screen.findByRole('link', { name: 'Parent' })
  const trigger = screen.getByRole('button', {
    name: parentId ? /add.*parent|new.*parent/i : /add.*general/i,
  })
  fireEvent.keyDown(trigger, { key: 'Enter' })
  fireEvent.click(await screen.findByRole('menuitem', { name: 'New HTML page' }))
  await waitFor(() =>
    expect(create).toHaveBeenCalledWith({
      kind: 'html',
      title: '',
      parent_id: parentId,
      private: false,
    }),
  )
})

it.each([
  [
    'files that stay behind',
    [{ id: 'a1', name: 'shared.pdf', reason: 'used' as const }],
    null,
    /1 file stays in General because pages or sources outside this move use it/,
  ],
  ['site that goes offline', [], 'engineering', /published site \/s\/engineering/],
])('names the %s before a dragged page moves to another project', async (_, files, site, note) => {
  const lab = { id: 'lab', slug: 'lab', name: 'Lab', role: 'editor' } as Project
  const change = {
    from_project_id: project.id,
    to_project_id: lab.id,
    items: 1,
    gained_total: 0,
    gained_access: [],
    widening: false,
    files_staying: files,
    site_offline: site,
  }
  const moves: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname
      if (request.method === 'POST' && path.endsWith('/move')) {
        const body = (await request.json()) as { dry_run?: boolean }
        if (!body.dry_run) moves.push(body)
        return Response.json({
          ...parent,
          applied: !body.dry_run,
          move_change: change,
          site_offline: site,
          undo_token: null,
        })
      }
      // The site that goes offline is the one of the project the page leaves.
      if (path === `/api/v1/projects/${project.id}/site`)
        return Response.json({ published_at: '2026-11-30T10:00:00Z' })
      if (path === `/api/v1/projects/${lab.id}/site`) return Response.json({ published_at: null })
      return Response.json(path.endsWith('/projects') ? [project, lab] : [])
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <MemoryRouter>
          <ProjectPageTree workspace={workspace} project={lab} pathname="/w/acme/p/general" />
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  const row = screen.getByRole('link', { name: 'Lab' })
  startDragging(
    {
      id: parent.id,
      projectId: project.id,
      parentId: null,
      ancestorIds: [],
      nextSiblingId: null,
      title: 'Parent',
    },
    { dataTransfer: { setData: () => {}, effectAllowed: 'none' } } as unknown as DragEvent,
  )
  fireEvent.dragOver(row)
  fireEvent.drop(row)

  const dialog = await screen.findByRole('dialog')
  await waitFor(() => expect(dialog).toHaveTextContent(note))
  expect(dialog).not.toHaveTextContent('is offline now')
  expect(moves).toEqual([])
  fireEvent.click(screen.getByRole('button', { name: 'Move here' }))
  await waitFor(() =>
    expect(moves).toEqual([
      expect.objectContaining({ confirm_widening: false, confirm_site_offline: site !== null }),
    ]),
  )
  stopDragging()
})
