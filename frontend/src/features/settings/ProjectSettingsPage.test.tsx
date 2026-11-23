import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Me, Project, Workspace } from '@/api/hooks'
import { queryKeys } from '@/api/hooks'
import type { Schemas } from '@/api/client'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ProjectLayout } from '@/features/projects/ProjectLayout'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { ProjectSettingsFrame } from './shell/pages'
import { SettingsSidebar } from './shell/SettingsIndex'
import { SettingsShell } from './shell/SettingsShell'

const workspace = {
  id: 'w1',
  slug: 'personal',
  name: 'Kate Bell',
  kind: 'personal',
  role: 'owner',
  clearance_rank: 30,
  page_display: { full_width: false, show_subpages: true, show_backlinks: true },
} as Workspace

const project = {
  id: 'p1',
  workspace_id: workspace.id,
  slug: 'notes',
  name: 'Notes',
  icon: '📚',
  visibility: 'workspace',
  default_level_rank: 10,
  fact_review_mode: 'auto',
  role: 'owner',
  page_display: { full_width: null, show_subpages: null, show_backlinks: null },
} as Project

function renderProject(
  path: string,
  {
    workspaceRole = workspace.role,
    projectRole = project.role,
    defaultOptions = null,
  }: {
    workspaceRole?: Workspace['role']
    projectRole?: Project['role']
    defaultOptions?: Schemas['TrashSummary']['default_project_options']
  } = {},
) {
  const currentWorkspace = { ...workspace, role: workspaceRole }
  let saved = { ...project, role: projectRole, is_default: defaultOptions !== null }
  const requests: string[] = []
  const updates: Partial<Project>[] = []
  const trashRequests: Schemas['TrashConfirmation'][] = []
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const request = input as Request
      const { pathname } = new URL(request.url)
      requests.push(pathname)
      let body: unknown = []
      if (pathname.endsWith('/projects')) body = [saved]
      if (pathname.endsWith('/levels')) {
        body = [
          { id: 'l1', name: 'Internal', rank: 10 },
          { id: 'l2', name: 'Restricted', rank: 20 },
        ]
      }
      if (pathname.endsWith('/projects/p1') && request.method === 'PATCH') {
        const update = (await request.json()) as Partial<Project>
        updates.push(update)
        saved = { ...saved, ...update }
        body = saved
      }
      if (pathname.endsWith('/projects/p1/make-default') && request.method === 'POST') {
        saved = { ...saved, is_default: true }
        return new Response(null, { status: 204 })
      }
      if (pathname.endsWith('/trash/project/p1/summary')) {
        body = {
          name: project.name,
          projects: null,
          pages: 0,
          databases: 0,
          whiteboards: 0,
          sources: 0,
          conversations: 0,
          files: 0,
          file_bytes: 0,
          members: 1,
          last_company_workspace: false,
          default_project_options: defaultOptions,
        } satisfies Schemas['TrashSummary']
      }
      if (pathname.endsWith('/trash/project/p1') && request.method === 'POST') {
        trashRequests.push((await request.json()) as Schemas['TrashConfirmation'])
        body = { name: project.name, purge_at: '2026-12-23T00:00:00Z' }
      }
      return new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, {
    user: { id: 'u1', name: 'Kate Bell' },
    workspaces: [currentWorkspace],
  } as Me)
  const router = createMemoryRouter(
    [
      {
        path: '/settings',
        element: (
          <>
            <SettingsSidebar appWorkspace={currentWorkspace} />
            <SettingsShell />
          </>
        ),
        children: [{ path: 'w/:ws/p/:project', element: <ProjectSettingsFrame /> }],
      },
      { path: '/settings/trash', element: null },
      { path: '/w/:ws/p/:project', element: <ProjectLayout /> },
    ],
    { initialEntries: [path] },
  )
  render(
    <QueryClientProvider client={client}>
      <ShellPageContext.Provider
        value={{
          workspace: currentWorkspace,
          setTitle: () => {},
          topBarSlots: { level: null, presence: null, actions: null },
        }}
      >
        <TooltipProvider>
          <RouterProvider router={router} />
        </TooltipProvider>
      </ShellPageContext.Provider>
    </QueryClientProvider>,
  )
  return { requests, updates, trashRequests }
}

describe('personal project settings', () => {
  beforeEach(async () => {
    localStorage.clear()
    sessionStorage.clear()
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('opens the shared project trash dialog from General settings', async () => {
    const user = userEvent.setup()
    renderProject('/settings/w/personal/p/notes', { projectRole: 'admin' })
    const section = await screen.findByRole('region', { name: 'Delete this project' })
    const trigger = within(section).getByRole('button', { name: 'Delete project…' })
    await user.click(trigger)
    const dialog = screen.getByRole('dialog', { name: 'Delete Notes?' })
    expect(within(dialog).getByRole('button', { name: 'Move to trash' })).toBeDisabled()
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(dialog).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })

  it('preselects the most recently updated replacement and submits the selected project', async () => {
    const user = userEvent.setup()
    const { trashRequests } = renderProject('/settings/w/personal/p/notes', {
      defaultOptions: [
        { id: 'recent', name: 'Recent' },
        { id: 'archive', name: 'Archive' },
      ],
    })
    await user.click(await screen.findByRole('button', { name: 'Delete project…' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Delete Notes?' }))
    const replacement = await dialog.findByRole('combobox', {
      name: 'This is the default project; new captures and items without a project will go to:',
    })
    expect(replacement).toHaveValue('recent')
    await user.selectOptions(replacement, 'archive')
    await user.type(dialog.getByRole('textbox', { name: 'Type Notes to confirm' }), 'Notes')
    await user.click(dialog.getByRole('button', { name: 'Move to trash' }))
    expect(trashRequests).toEqual([
      { name: 'Notes', confirm_last_company_workspace: false, new_default_project_id: 'archive' },
    ])
  })

  it('explains what happens when deleting the only active project', async () => {
    const user = userEvent.setup()
    renderProject('/settings/w/personal/p/notes', { defaultOptions: [] })
    await user.click(await screen.findByRole('button', { name: 'Delete project…' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Delete Notes?' }))
    expect(await dialog.findByText(/A new General project will become the default/)).toBeVisible()
    expect(dialog.queryByRole('combobox')).not.toBeInTheDocument()
  })

  it('lets a workspace admin make the project the default', async () => {
    const user = userEvent.setup()
    renderProject('/settings/w/personal/p/notes', { workspaceRole: 'admin', projectRole: 'admin' })
    await user.click(await screen.findByRole('button', { name: 'Make default project' }))
    expect(
      await screen.findByText('New captures and items without a project go here.'),
    ).toBeVisible()
  })

  it.each([
    { workspaceRole: 'admin', projectRole: 'admin' },
    { workspaceRole: 'owner', projectRole: 'editor' },
  ] as const)(
    'hides project deletion for a $workspaceRole with project role $projectRole',
    async (roles) => {
      renderProject('/settings/w/personal/p/notes', roles)
      await screen.findByRole('heading', { name: 'Settings of Notes' })
      expect(screen.queryByRole('region', { name: 'Delete this project' })).not.toBeInTheDocument()
    },
  )

  it('edits personal settings without displaying or requesting people settings', async () => {
    const user = userEvent.setup()
    const { requests, updates } = renderProject('/settings/w/personal/p/notes')
    const name = await screen.findByRole('textbox', { name: 'Project name' })
    expect(screen.queryByText('Who can see it')).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Members' })).not.toBeInTheDocument()
    expect(screen.getByText('Projects of Personal')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Notes' })).toHaveAttribute('aria-current', 'page')
    const level = screen.getByRole('combobox', { name: 'Default confidentiality level' })
    await within(level).findByRole('option', { name: 'Restricted' })
    expect(level).toHaveValue('10')
    await user.selectOptions(level, '20')
    expect(screen.getByRole('link', { name: 'Sources' })).toHaveAttribute(
      'href',
      '/w/personal/p/notes/sources',
    )
    expect(screen.getByRole('link', { name: 'Automations' })).toHaveAttribute(
      'href',
      '/w/personal/p/notes/automations',
    )

    await user.clear(name)
    await user.type(name, 'Research')
    await user.click(screen.getByRole('radio', { name: /Review them first/ }))
    await user.click(screen.getByRole('button', { name: 'Change icon' }))
    await user.click(await screen.findByRole('button', { name: 'Remove' }))
    await user.click(screen.getByRole('button', { name: 'Save changes' }))

    expect(await screen.findByRole('heading', { name: 'Settings of Research' })).toBeInTheDocument()
    expect(updates).toEqual([
      { name: 'Research', icon: null, default_level_rank: 20, fact_review_mode: 'queue' },
    ])
    expect(requests.some((path) => /\/(access|members)$/.test(path))).toBe(false)
  })

  it('renames a personal project and changes its icon from the project header', async () => {
    const user = userEvent.setup()
    const { updates } = renderProject('/w/personal/p/notes')
    const header = within(await screen.findByRole('banner'))
    expect(screen.getByRole('link', { name: 'Settings' })).toHaveAttribute(
      'href',
      '/settings/w/personal/p/notes',
    )

    await user.click(header.getByRole('button', { name: 'Rename project' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Rename project' }))
    const name = dialog.getByRole('textbox', { name: 'Project name' })
    await user.clear(name)
    await user.type(name, 'Research')
    await user.click(dialog.getByRole('button', { name: 'Save changes' }))
    expect(await header.findByRole('heading', { name: 'Research' })).toBeInTheDocument()

    await user.click(await header.findByRole('button', { name: 'Change icon' }))
    await user.click(await screen.findByRole('button', { name: 'Remove' }))
    expect(updates).toEqual([{ name: 'Research' }, { icon: null }])
  })
})
