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
import { SettingsSidebar } from './shell/SettingsIndex'
import { SettingsShell } from './shell/SettingsShell'

const workspace = {
  id: 'w1',
  slug: 'personal',
  name: 'Kate Bell',
  kind: 'personal',
  role: 'owner',
  clearance_rank: 30,
  duties: [],
  role_needed: { create_projects: 'admin', export: 'guest' },
  page_display: { full_width: false, show_subpages: true, show_backlinks: true },
} as unknown as Workspace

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
    merge = false,
    mergeConflict,
    crossWorkspace = false,
    projectName = project.name,
  }: {
    workspaceRole?: Workspace['role']
    projectRole?: Project['role']
    defaultOptions?: Schemas['TrashSummary']['default_project_options']
    merge?: boolean
    mergeConflict?: Schemas['ErrorResponse']
    crossWorkspace?: boolean
    projectName?: string
  } = {},
) {
  const currentWorkspace = { ...workspace, role: workspaceRole }
  const destinationWorkspace = {
    ...workspace,
    id: 'w2',
    slug: 'studio',
    name: 'Studio',
    role: 'admin',
  }
  let saved = {
    ...project,
    name: projectName,
    role: projectRole,
    is_default: defaultOptions !== null,
  }
  const requests: string[] = []
  const updates: Partial<Project>[] = []
  const trashRequests: Schemas['TrashConfirmation'][] = []
  const mergeRequests: Schemas['ProjectMergeInput'][] = []
  const previewTargets: (string | null)[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const request = input as Request
      const { pathname, searchParams } = new URL(request.url)
      requests.push(pathname)
      let body: unknown = []
      if (pathname.endsWith('/instance')) body = { capabilities: [], page_layout: 'stacked' }
      if (pathname.endsWith('/agent-guide')) body = { markdown: '', content: {}, max_length: 100 }
      if (pathname.endsWith('/page-display-overrides')) body = { total: 0, pages: [] }
      if (pathname.endsWith('/projects')) {
        body = [
          saved,
          ...(merge
            ? [
                { ...project, id: 'target', slug: 'archive', name: 'Archive' },
                { ...project, id: 'blocked', name: 'Blocked' },
                { ...project, id: 'viewer', name: 'Read only', role: 'viewer' },
                { ...project, id: 'elsewhere', name: 'Elsewhere', workspace_id: 'w2' },
              ]
            : []),
        ]
      }
      if (pathname.endsWith('/projects/p1/merge-into/preview')) {
        const destination =
          searchParams.get('target_project_id') ?? searchParams.get('target_workspace_id')
        previewTargets.push(destination)
        if (destination === 'blocked') {
          return Response.json(
            mergeConflict ?? {
              detail: 'Private pages stay in their project',
              code: 'page.private_move',
              params: {},
            },
            { status: 409 },
          )
        }
        body = {
          source_name: saved.name,
          counts: {
            pages: 2,
            databases: 0,
            whiteboards: 1,
            memory_items: 0,
            connections: 0,
            automations: 0,
            forms: 0,
            sites: 0,
          },
          blockers:
            destination === 'elsewhere'
              ? [{ code: 'relations', count: null, names: ['External database'], rank: null }]
              : [],
          level_mapping:
            destination === 'w2'
              ? [
                  {
                    source_rank: 10,
                    source_name: 'Internal',
                    target_rank: 20,
                    target_name: 'Restricted',
                    count: 2,
                  },
                  {
                    source_rank: 30,
                    source_name: 'Confidential',
                    target_rank: 30,
                    target_name: 'Confidential',
                    count: 1,
                  },
                ]
              : [],
          people_not_in_destination:
            destination === 'w2' ? [{ user_id: 'u3', name: 'Alex Bell' }] : [],
          people_not_in_destination_count: destination === 'w2' ? 1 : 0,
          gained_total: 1,
          gained_access: [{ role: 'editor', clearance_rank: 10, count: 1 }],
        } satisfies Schemas['ProjectMergePreview']
      }
      if (pathname.endsWith('/projects/p1/merge-into') && request.method === 'POST') {
        mergeRequests.push((await request.json()) as Schemas['ProjectMergeInput'])
        body = crossWorkspace
          ? {
              container_page_id: null,
              target_project_id: 'new-project',
              target_project_slug: 'notes',
            }
          : {
              container_page_id: 'container',
              target_project_id: 'target',
              target_project_slug: 'archive',
            }
      }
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
    workspaces: crossWorkspace ? [destinationWorkspace, currentWorkspace] : [currentWorkspace],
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
        children: [{ path: '*', element: null }],
      },
      { path: '/settings/trash', element: null },
      { path: '/w/:ws/p/:project', element: <ProjectLayout /> },
      { path: '/w/:ws/p/:project/pages/:pageId', element: null },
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
  return { requests, updates, trashRequests, previewTargets, mergeRequests, router }
}

/** Opens "Advanced", where the rare lines of a project are. */
async function advanced(user: ReturnType<typeof userEvent.setup>, name = 'Advanced') {
  await user.click(await screen.findByRole('button', { name: new RegExp(`^${name}`) }))
}

describe('personal project settings', () => {
  beforeEach(async () => {
    localStorage.clear()
    sessionStorage.clear()
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('previews eligible destinations and requires the exact project name before moving', async () => {
    const user = userEvent.setup()
    const { previewTargets, mergeRequests, router } = renderProject(
      '/settings/w/personal/p/notes',
      {
        merge: true,
      },
    )
    await advanced(user)
    await user.click(await screen.findByRole('button', { name: 'Move into another project' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Move into another project' }))
    const archive = await dialog.findByRole('option', { name: 'Archive' })
    expect(dialog.queryByRole('option', { name: 'Notes' })).not.toBeInTheDocument()
    expect(dialog.queryByRole('option', { name: 'Read only' })).not.toBeInTheDocument()
    expect(dialog.queryByRole('option', { name: 'Elsewhere' })).not.toBeInTheDocument()
    expect(dialog.queryByRole('button', { name: 'Move project' })).not.toBeInTheDocument()

    await user.click(archive)
    expect(await dialog.findByText('1 person gains access')).toBeInTheDocument()
    expect(dialog.getByText('Editor')).toBeInTheDocument()
    expect(dialog.getByText('2', { selector: 'dd' })).toBeInTheDocument()
    expect(dialog.getByText('pages', { selector: 'dt' })).toBeInTheDocument()
    expect(dialog.queryByText('databases', { selector: 'dt' })).not.toBeInTheDocument()
    expect(
      dialog.getByText(/becomes the page “Notes” in “Archive”.*trash for 30 days/),
    ).toBeVisible()
    const name = dialog.getByRole('textbox', { name: 'Type “Notes” to confirm' })
    const submit = dialog.getByRole('button', { name: 'Move project' })
    await user.type(name, 'notes')
    expect(submit).toBeDisabled()
    await user.clear(name)
    await user.type(name, 'Notes')
    expect(submit).toBeEnabled()

    await user.click(dialog.getByRole('button', { name: 'Back' }))
    await user.click(dialog.getByRole('option', { name: 'Blocked' }))
    await dialog.findByRole('alert')
    expect(dialog.getByRole('button', { name: 'Move project' })).toBeDisabled()
    expect(dialog.queryByText('1 person gains access')).not.toBeInTheDocument()
    await user.click(dialog.getByRole('button', { name: 'Back' }))
    await user.click(dialog.getByRole('option', { name: 'Archive' }))
    const confirmation = await dialog.findByRole('textbox', { name: 'Type “Notes” to confirm' })
    expect(confirmation).toHaveValue('')
    await user.type(confirmation, 'Notes')
    expect(previewTargets).toEqual(['target', 'blocked', 'target'])
    await user.click(dialog.getByRole('button', { name: 'Move project' }))
    await vi.waitFor(() =>
      expect(router.state.location.pathname).toBe('/w/personal/p/archive/pages/container'),
    )
    expect(mergeRequests).toEqual([{ target_project_id: 'target', confirm_name: 'Notes' }])
  })

  it('filters by project and workspace and selects a result with the keyboard', async () => {
    const user = userEvent.setup()
    const { previewTargets } = renderProject('/settings/w/personal/p/notes', {
      merge: true,
      crossWorkspace: true,
    })
    await advanced(user)
    await user.click(await screen.findByRole('button', { name: 'Move into another project' }))
    const dialog = within(screen.getByRole('dialog'))
    const search = dialog.getByRole('combobox', { name: 'Search projects or workspaces' })
    expect(search).toHaveFocus()
    await dialog.findByRole('option', { name: 'Elsewhere' })
    expect(dialog.getAllByRole('group')[0]).toHaveAccessibleName('Personal')

    await user.type(search, 'arch')
    expect(dialog.getAllByRole('option')).toHaveLength(1)
    expect(dialog.getByRole('option', { name: 'Archive' })).toBeVisible()
    await user.clear(search)
    await user.type(search, 'missing{Enter}')
    expect(dialog.getByRole('status')).toHaveTextContent('No destinations match your search.')
    expect(previewTargets).toEqual([])
    await user.clear(search)
    await user.type(search, 'STUDIO')
    expect(dialog.queryByRole('group', { name: 'Personal' })).not.toBeInTheDocument()
    const existing = dialog.getByRole('option', { name: 'Elsewhere' })
    const create = dialog.getByRole('option', { name: 'New project in Studio' })
    expect(search).toHaveAttribute('aria-activedescendant', existing.id)
    await user.keyboard('{ArrowDown}')
    expect(search).toHaveAttribute('aria-activedescendant', create.id)
    await user.keyboard('{ArrowUp}')
    expect(existing).toHaveAttribute('aria-selected', 'true')
    await user.keyboard('{ArrowDown}{Enter}')
    expect(dialog.getByRole('heading', { name: 'Review move' })).toHaveFocus()
    expect(await dialog.findByText(/becomes a new project in Studio/)).toBeVisible()
    expect(previewTargets).toEqual(['w2'])
  })

  it('returns to the destination search with its filter and clears confirmation', async () => {
    const user = userEvent.setup()
    const { mergeRequests } = renderProject('/settings/w/personal/p/notes', { merge: true })
    await advanced(user)
    await user.click(await screen.findByRole('button', { name: 'Move into another project' }))
    const dialog = within(screen.getByRole('dialog'))
    await user.type(dialog.getByRole('combobox'), 'archive')
    await user.keyboard('{Enter}')
    const confirmation = await dialog.findByRole('textbox', { name: 'Type “Notes” to confirm' })
    await user.type(confirmation, 'Notes')
    expect(dialog.getByRole('button', { name: 'Move project' })).toBeEnabled()
    await user.click(dialog.getByRole('button', { name: 'Back' }))
    const search = dialog.getByRole('combobox')
    expect(search).toHaveFocus()
    expect(search).toHaveValue('archive')
    await user.keyboard('{Enter}')
    expect(await dialog.findByRole('textbox', { name: 'Type “Notes” to confirm' })).toHaveValue('')
    expect(dialog.getByRole('button', { name: 'Move project' })).toBeDisabled()
    expect(mergeRequests).toEqual([])
  })

  it('shows workspace blockers and moves into a new project', async () => {
    const user = userEvent.setup()
    const { mergeRequests, router } = renderProject('/settings/w/personal/p/notes', {
      merge: true,
      crossWorkspace: true,
    })
    await advanced(user)
    await user.click(await screen.findByRole('button', { name: 'Move into another project' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Move into another project' }))
    const studio = within(dialog.getByRole('group', { name: 'Studio' }))
    const existing = await studio.findByRole('option', { name: 'Elsewhere' })
    await user.click(existing)
    const blocker = await dialog.findByRole('alert')
    expect(within(blocker).getByRole('heading', { name: 'Move blocked' })).toBeVisible()
    expect(blocker).toHaveTextContent('Remove relations between databases')
    expect(blocker).toHaveTextContent('External database')
    expect(dialog.getByRole('button', { name: 'Move project' })).toBeDisabled()

    await user.click(dialog.getByRole('button', { name: 'Back' }))
    await user.click(dialog.getByRole('option', { name: 'New project in Studio' }))
    expect(await dialog.findByText('Internal')).toBeVisible()
    expect(dialog.getByText('Restricted')).toBeVisible()
    expect(dialog.queryByText('Confidential')).not.toBeInTheDocument()
    expect(dialog.getByText('Alex Bell')).toBeVisible()
    await user.type(dialog.getByRole('textbox', { name: 'Type “Notes” to confirm' }), 'Notes')
    await user.click(dialog.getByRole('button', { name: 'Move project' }))
    await vi.waitFor(() => expect(router.state.location.pathname).toBe('/w/studio/p/notes'))
    expect(mergeRequests).toEqual([{ target_workspace_id: 'w2', confirm_name: 'Notes' }])
  })

  it('hides the move action from a source workspace admin', async () => {
    const user = userEvent.setup()
    renderProject('/settings/w/personal/p/notes', {
      merge: true,
      crossWorkspace: true,
      workspaceRole: 'admin',
      projectRole: 'admin',
    })
    await advanced(user)
    await screen.findByRole('switch', { name: 'Gathers what has no project' })
    expect(
      screen.queryByRole('button', { name: 'Move into another project' }),
    ).not.toBeInTheDocument()
  })

  it('uses the stored name for confirmation when the default project name is translated', async () => {
    await i18n.changeLanguage('it')
    const user = userEvent.setup()
    renderProject('/settings/w/personal/p/notes', {
      merge: true,
      defaultOptions: [],
      projectName: 'General',
    })
    await advanced(user, 'Avanzate')
    await user.click(await screen.findByRole('button', { name: 'Sposta in un altro progetto' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Sposta in un altro progetto' }))
    await user.click(await dialog.findByRole('option', { name: 'Archive' }))
    const name = await dialog.findByRole('textbox', { name: 'Digita «General» per confermare' })
    const submit = dialog.getByRole('button', { name: 'Sposta progetto' })
    await user.type(name, 'Generale')
    expect(submit).toBeDisabled()
    await user.clear(name)
    await user.type(name, 'General')
    expect(submit).toBeEnabled()
  })

  it.each([
    {
      language: 'en',
      title: 'Move into another project',
      code: 'project.merge_personal_connections',
      params: { count: 2 },
      message: '2 personal connections belong to other people.',
    },
    {
      language: 'it',
      title: 'Sposta in un altro progetto',
      code: 'project.merge_personal_connections',
      params: { count: 1 },
      message: '1 connessione personale appartiene a un’altra persona.',
    },
    {
      language: 'en',
      title: 'Move into another project',
      code: 'project.merge_claude_database',
      params: { kind: 'tasks', level_rank: 10 },
      message: 'Both projects have a Claude Code task database at level 10.',
    },
    {
      language: 'it',
      title: 'Sposta in un altro progetto',
      code: 'project.merge_claude_receipts',
      params: {},
      message: 'Le ricevute Claude Code corrispondenti fanno riferimento a contenuti diversi.',
    },
  ])('shows $code in $language', async ({ language, title, code, params, message }) => {
    await i18n.changeLanguage(language)
    const user = userEvent.setup()
    renderProject('/settings/w/personal/p/notes', {
      merge: true,
      mergeConflict: { detail: 'Conflict', code, params },
    })
    await advanced(user, language === 'it' ? 'Avanzate' : 'Advanced')
    await user.click(await screen.findByRole('button', { name: title }))
    const dialog = within(screen.getByRole('dialog', { name: title }))
    await user.click(await dialog.findByRole('option', { name: 'Blocked' }))
    expect(await dialog.findByRole('alert')).toHaveTextContent(message)
  })

  it('opens the trash dialog of the project', async () => {
    const user = userEvent.setup()
    renderProject('/settings/w/personal/p/notes', { projectRole: 'admin' })
    await advanced(user)
    const trigger = await screen.findByRole('button', { name: 'Delete' })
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
    await advanced(user)
    await user.click(await screen.findByRole('button', { name: 'Delete' }))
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
    await advanced(user)
    await user.click(await screen.findByRole('button', { name: 'Delete' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Delete Notes?' }))
    expect(await dialog.findByText(/A new General project will become the default/)).toBeVisible()
    expect(dialog.queryByRole('combobox')).not.toBeInTheDocument()
  })

  it('lets a workspace admin make the project the default', async () => {
    const user = userEvent.setup()
    renderProject('/settings/w/personal/p/notes', { workspaceRole: 'admin', projectRole: 'admin' })
    await advanced(user)
    const line = await screen.findByRole('switch', { name: 'Gathers what has no project' })
    await user.click(line)
    expect(await screen.findByText('Yes, this one')).toBeVisible()
    // The job is only handed over from the project that takes it.
    expect(line).toBeDisabled()
  })

  it('hides project deletion from who does not own the workspace', async () => {
    const user = userEvent.setup()
    renderProject('/settings/w/personal/p/notes', { workspaceRole: 'admin', projectRole: 'admin' })
    await advanced(user)
    expect(screen.queryByRole('button', { name: 'Delete' })).not.toBeInTheDocument()
  })

  it('saves each line by itself, without asking about people', async () => {
    const user = userEvent.setup()
    const { requests, updates } = renderProject('/settings/w/personal/p/notes')
    expect(await screen.findByRole('heading', { name: 'Notes' })).toBeVisible()
    expect(screen.queryByText('Who can open it')).not.toBeInTheDocument()
    expect(screen.queryByText('People of the project')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /^Name/ }))
    const name = screen.getByRole('textbox', { name: 'Name' })
    await user.clear(name)
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(screen.getByText('Give the project a name.')).toBeVisible()
    await user.type(name, 'Research{Enter}')
    expect(await screen.findByRole('heading', { name: 'Research' })).toBeVisible()

    await user.click(screen.getByRole('button', { name: /^New things start as/ }))
    await user.click(await screen.findByRole('radio', { name: 'Restricted' }))
    await advanced(user)
    await user.click(screen.getByRole('button', { name: /^What Syna learns by itself/ }))
    await user.click(screen.getByRole('radio', { name: /^Someone checks it first/ }))
    await vi.waitFor(() => expect(updates).toHaveLength(3))
    await user.click((await screen.findAllByRole('button', { name: 'Undo' })).at(-1)!)
    await vi.waitFor(() =>
      expect(updates).toEqual([
        { name: 'Research' },
        { default_level_rank: 20 },
        { fact_review_mode: 'queue' },
        { fact_review_mode: 'auto' },
      ]),
    )
    expect(requests.some((path) => /\/(access|members)$/.test(path))).toBe(false)
  })

  it('renames a personal project and changes its icon from the project header', async () => {
    const user = userEvent.setup()
    const { updates } = renderProject('/w/personal/p/notes')
    const header = within(await screen.findByRole('banner'))
    await user.click(screen.getByRole('button', { name: 'More' }))
    expect(screen.getByRole('menuitem', { name: 'Settings' })).toBeVisible()
    await user.keyboard('{Escape}')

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
