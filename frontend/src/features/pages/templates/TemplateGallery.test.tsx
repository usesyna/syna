import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import type { components } from '@/api/schema'
import i18n from '@/i18n'
import { SaveTemplateDialog } from './SaveTemplateDialog'
import { TemplateGallery } from './TemplateGallery'
import type { GalleryRequest } from './TemplateGallery'

const post = vi.fn()
vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  return { ...actual, api: { ...actual.api, POST: (...args: unknown[]) => post(...args) } }
})

const workspace = {
  id: 'w1',
  slug: 'acme',
  name: 'Acme',
  role: 'editor',
  kind: 'company',
} as Workspace
const handbook = {
  id: 'p1',
  workspace_id: 'w1',
  slug: 'handbook',
  name: 'Handbook',
  default_level_rank: 10,
  role: 'editor',
} as Project
const operations = { ...handbook, id: 'p2', slug: 'operations', name: 'Operations' }
const templates: components['schemas']['PageTemplateOut'][] = [
  {
    id: 'meeting-notes',
    name: 'Meeting notes',
    description: 'Agenda and actions',
    scope: 'built_in',
    level_rank: null,
    can_manage: false,
    project_id: null,
    preview: '## Agenda',
  },
  {
    id: 'saved',
    name: 'Weekly plan',
    description: 'Operations template',
    scope: 'workspace',
    can_manage: true,
    project_id: 'p2',
    level_rank: 20,
    preview: '## Weekly updates',
  },
]
const preset: components['schemas']['DatabasePresetOut'] = {
  id: 'issue-tracker',
  name: 'Issue tracker',
  summary: 'Track issues',
  description: 'Issues and due dates',
  properties: [
    { key: 'title', name: 'Title', options: [], type: 'title' },
    { key: 'status', name: 'Status', options: ['Open'], type: 'status' },
  ],
  views: [{ name: 'All issues', layout: 'table', date: null, group: null }],
  examples: [{ title: 'Example issue', values: { status: 'Open' } }],
  suggestions: ['Notify the reporter when done.'],
}

function setup(children: ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false } },
  })
  client.setQueryData(queryKeys.me, { user: { id: 'u1' }, workspaces: [workspace] })
  client.setQueryData(queryKeys.projects(workspace.id), [handbook, operations])
  client.setQueryData(queryKeys.levels(workspace.id), [
    { id: 'l0', rank: 0, name: 'Public', color: '#16a34a' },
    { id: 'l10', rank: 10, name: 'Internal', color: '#2563eb' },
    { id: 'l20', rank: 20, name: 'Restricted', color: '#d97706' },
  ])
  client.setQueryData(['page-templates', workspace.id, 'en'], templates)
  client.setQueryData(
    ['page-templates', workspace.id, 'it'],
    [{ ...templates[0], name: 'Verbale di riunione', preview: '## Ordine del giorno' }],
  )
  client.setQueryData(['database-presets', workspace.id, 'en'], [preset])
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <MemoryRouter>{children}</MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  )
}

function gallery(request: GalleryRequest) {
  const onClose = vi.fn()
  setup(<TemplateGallery workspace={workspace} request={request} onClose={onClose} />)
  return onClose
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
  post.mockReset()
  post.mockResolvedValue({
    data: { id: 'created' },
    response: new Response(null, { status: 201 }),
  })
})

describe('the template gallery', () => {
  it('previews built-in templates in either language and uses the selected parent', async () => {
    const user = userEvent.setup()
    const onClose = gallery({
      kind: 'page',
      project: handbook,
      parent: { id: 'parent', title: 'Project plan', level_rank: 10 },
    })
    const dialog = within(screen.getByRole('dialog', { name: 'New page from template' }))
    expect(dialog.getByRole('heading', { name: 'Agenda' })).toBeVisible()
    await user.click(dialog.getByRole('button', { name: 'Italiano' }))
    expect(dialog.getByRole('heading', { name: 'Ordine del giorno' })).toBeVisible()
    await user.click(dialog.getByRole('button', { name: 'Use this template' }))
    expect(post).toHaveBeenCalledExactlyOnceWith(
      '/api/v1/projects/{project_id}/pages/from-template',
      {
        params: { path: { project_id: 'p1' } },
        body: { template_id: 'meeting-notes', language: 'it', parent_id: 'parent' },
      },
    )
    await waitFor(() => expect(onClose).toHaveBeenCalledOnce())
  })

  it('limits a saved template to its original project', async () => {
    const user = userEvent.setup()
    gallery({ kind: 'page', project: handbook })
    const dialog = within(screen.getByRole('dialog'))
    await user.click(dialog.getByRole('button', { name: 'By Acme' }))
    expect(dialog.getByRole('heading', { name: 'Weekly updates' })).toBeVisible()
    const destination = within(dialog.getByRole('combobox', { name: 'Create in' }))
    expect(destination.getAllByRole('option')).toHaveLength(1)
    expect(destination.getByRole('option', { name: 'Operations' })).toBeVisible()
    await user.click(dialog.getByRole('button', { name: 'Use this template' }))
    expect(post).toHaveBeenCalledExactlyOnceWith(
      '/api/v1/projects/{project_id}/pages/from-template',
      {
        params: { path: { project_id: 'p2' } },
        body: { template_id: 'saved', language: 'en', parent_id: null },
      },
    )
  })

  it.each([
    { target: 'parent', projectId: 'p1', parentId: 'parent', rank: 0, level: 'Public' },
    { target: 'p2', projectId: 'p2', parentId: null, rank: 10, level: 'Internal' },
  ])('creates a blank page at its previewed $level level', async (scenario) => {
    const user = userEvent.setup()
    gallery({
      kind: 'page',
      project: handbook,
      parent: { id: 'parent', title: 'Project plan', level_rank: 0 },
    })
    const dialog = within(screen.getByRole('dialog'))
    await user.click(dialog.getByRole('button', { name: 'By Acme' }))
    const destination = dialog.getByRole('combobox', { name: 'Create in' })
    expect(destination).toHaveValue('p2')
    expect(destination).toHaveAccessibleDescription('Restricted')

    await user.click(dialog.getByRole('button', { name: 'Blank page' }))
    expect(post).not.toHaveBeenCalled()
    expect(destination).toHaveValue('parent')
    await user.selectOptions(destination, scenario.target)
    expect(destination).toHaveAccessibleDescription(scenario.level)
    await user.click(dialog.getByRole('button', { name: 'Create blank page' }))
    expect(post).toHaveBeenCalledExactlyOnceWith('/api/v1/projects/{project_id}/pages', {
      params: { path: { project_id: scenario.projectId } },
      body: { title: '', kind: 'doc', parent_id: scenario.parentId, level_rank: scenario.rank },
    })
  })

  it('sends the preset and example option in a single creation request', async () => {
    const user = userEvent.setup()
    gallery({ kind: 'database', project: handbook })
    const dialog = within(screen.getByRole('dialog', { name: 'New database' }))
    expect(dialog.getByRole('rowheader', { name: 'Example issue' })).toBeVisible()
    await user.click(dialog.getByRole('checkbox', { name: 'Add example rows' }))
    await user.click(dialog.getByRole('button', { name: 'Create “Issue tracker”' }))
    expect(post).toHaveBeenCalledExactlyOnceWith(
      '/api/v1/projects/{project_id}/databases/from-preset',
      {
        params: { path: { project_id: 'p1' } },
        body: { preset: 'issue-tracker', language: 'en', parent_id: null, example_rows: true },
      },
    )
  })

  it('can save a workspace template with headings and blocks only', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    setup(
      <SaveTemplateDialog
        page={{ id: 'page', title: 'Planning' } as components['schemas']['PageOut']}
        workspaceId={workspace.id}
        personalWorkspace={false}
        onClose={onClose}
      />,
    )
    const dialog = within(screen.getByRole('dialog', { name: 'Save as template' }))
    await user.click(dialog.getByRole('radio', { name: /Workspace members/ }))
    await user.click(dialog.getByRole('button', { name: 'Headings and blocks only' }))
    await user.click(dialog.getByRole('button', { name: 'Save template' }))
    expect(post).toHaveBeenCalledExactlyOnceWith('/api/v1/pages/{page_id}/templates', {
      params: { path: { page_id: 'page' } },
      body: { name: 'Planning', description: '', shared: true, structure_only: true },
    })
    await waitFor(() => expect(onClose).toHaveBeenCalledOnce())
  })
})
