import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ProjectPageTree } from './ProjectPageTree'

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
