import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import type { components } from '@/api/schema'
import { databaseKeys } from '@/features/databases/api'
import i18n from '@/i18n'
import { CreateProjectDialog, creationPlan } from './CreateProjectDialog'

const post = vi.fn()
const get = vi.fn()
vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  return {
    ...actual,
    api: {
      ...actual.api,
      GET: (...args: unknown[]) => get(...args),
      POST: (...args: unknown[]) => post(...args),
    },
  }
})

const workspace = {
  id: 'w1',
  slug: 'acme',
  name: 'Acme',
  role: 'admin',
  kind: 'company',
  clearance_rank: 20,
} as Workspace
type Template = components['schemas']['ProjectTemplateOut']
const builtIn: Pick<Template, 'scope' | 'databases' | 'automations' | 'include_content' | 'files'> =
  { scope: 'built_in', databases: [], automations: [], include_content: false, files: 0 }
const client: components['schemas']['ProjectTemplateOut'] = {
  id: 'client',
  name: 'Client project',
  description: 'A one-pager, kickoff notes and a decision log.',
  pages: [
    {
      id: 'project',
      title: 'Project one-pager',
      sections: ['Goal', 'Scope'],
      depth: 0,
      position: 0,
    },
    { id: 'meeting-notes', title: 'Meeting notes', sections: [], depth: 0, position: 0 },
  ],
  database: {
    title: 'Decisions',
    fields: [
      { name: 'Decision', type: 'title', options: [] },
      { name: 'Status', type: 'status', options: ['Proposed', 'Decided', 'Superseded'] },
      { name: 'Review date', type: 'date', options: [] },
    ],
    views: [
      { name: 'All decisions', layout: 'table', group: null, date: null, filter: null },
      {
        name: 'To review',
        layout: 'list',
        group: null,
        date: null,
        filter: {
          field: 'Review date',
          operator: 'on_or_before',
          options: [],
          value: 'today',
          end: null,
          literal_value: false,
          literal_end: false,
        },
      },
      {
        name: 'Settled',
        layout: 'list',
        group: null,
        date: null,
        filter: {
          field: 'Status',
          operator: 'is_any_of',
          options: ['Decided', 'Superseded'],
          value: null,
          end: null,
          literal_value: false,
          literal_end: false,
        },
      },
    ],
    automations: ['On the review date, notify the decision maker.'],
    rows: 0,
    estimate: false,
    conditional: false,
    depth: 0,
    position: 0,
  },
  ...builtIn,
}
const release: components['schemas']['ProjectTemplateOut'] = {
  id: 'release',
  name: 'Product release',
  description: 'A launch plan and the issues to close.',
  pages: [{ id: 'launch', title: 'Launch plan', sections: [], depth: 0, position: 0 }],
  database: null,
  ...builtIn,
}
const studio: components['schemas']['ProjectTemplateOut'] = {
  id: '6f1c2a54-9d1e-4f43-8a39-2b0c1d7e5a10',
  scope: 'workspace',
  name: 'Studio kit',
  description: '',
  pages: [
    { id: 'p-brief', title: 'Brief', sections: ['Goal'], depth: 0, position: 0 },
    { id: 'p-notes', title: 'Notes', sections: [], depth: 1, position: 2 },
  ],
  database: null,
  databases: [
    {
      title: 'Clients',
      fields: [{ name: 'Name', type: 'title', options: [] }],
      views: [{ name: 'All', layout: 'table', group: null, date: null, filter: null }],
      automations: [],
      rows: 2,
      estimate: true,
      conditional: false,
      depth: 1,
      position: 1,
    },
  ],
  automations: ['Welcome new clients'],
  include_content: true,
  files: 0,
}

function open(
  onOpenChange: (open: boolean) => void = () => {},
  templates: Template[] = [client, release],
) {
  const queries = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false } },
  })
  queries.setQueryData(queryKeys.projects(workspace.id), [
    { id: 'p0', slug: 'general', name: 'General', is_default: true, default_level_rank: 10 },
  ])
  queries.setQueryData(queryKeys.levels(workspace.id), [
    { id: 'l0', rank: 0, name: 'Public', color: '#16a34a' },
    { id: 'l10', rank: 10, name: 'Internal', color: '#2563eb' },
  ])
  queries.setQueryData(['project-templates', workspace.id, 'en'], templates)
  render(
    <QueryClientProvider client={queries}>
      <MemoryRouter>
        <CreateProjectDialog
          workspace={workspace}
          workspaceLabel="Acme"
          open
          onOpenChange={onOpenChange}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return queries
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
  post.mockReset()
  get.mockReset()
  // Templates not already in the cache stay loading; other reads fail.
  get.mockImplementation((path: string) =>
    path.endsWith('/project-templates') ? new Promise(() => {}) : Promise.reject(new Error()),
  )
  post.mockResolvedValue({
    data: { id: 'p1', slug: 'riva', name: 'Riva' },
    response: new Response(null, { status: 201 }),
  })
})

describe('creationPlan', () => {
  it('keeps the starting page and drops automations with their database', () => {
    const titles = (skip: string[]) =>
      creationPlan(client, new Set(skip)).map((item) => `${item.kind}:${item.title}`)
    expect(titles([])).toEqual([
      'page:Project one-pager',
      'page:Meeting notes',
      'database:Decisions',
      'view:All decisions',
      'view:To review',
      'view:Settled',
      'automation:On the review date, notify the decision maker.',
    ])
    expect(titles(['project', 'meeting-notes', 'automations'])).toEqual([
      'page:Project one-pager',
      'database:Decisions',
      'view:All decisions',
      'view:To review',
      'view:Settled',
    ])
    expect(titles(['database'])).toEqual(['page:Project one-pager', 'page:Meeting notes'])
  })

  it('lays out a saved template as its tree, with the project rules last', () => {
    const plan = (skip: string[]) =>
      creationPlan(studio, new Set(skip)).map((item) => [item.kind, item.title, item.depth])
    expect(plan([])).toEqual([
      ['page', 'Brief', 0],
      ['database', 'Clients', 1],
      ['view', 'All', 2],
      ['page', 'Notes', 1],
      ['automation', 'Welcome new clients', 0],
    ])
    expect(plan(['automations']).map(([, title]) => title)).toEqual([
      'Brief',
      'Clients',
      'All',
      'Notes',
    ])
  })
})

describe('the new project dialog', () => {
  it('offers templates saved from projects next to the built-in ones', async () => {
    const user = userEvent.setup()
    open(undefined, [client, release, studio])
    const gallery = within(screen.getByRole('dialog', { name: 'New project from a template' }))
    expect(gallery.getByRole('heading', { name: 'Saved from projects' })).toBeVisible()
    await user.click(gallery.getByRole('button', { name: /Studio kit/ }))
    expect(gallery.getByRole('button', { name: /This workspace · With content/ })).toBeVisible()
    await user.click(gallery.getByText('Clients'))
    // Some rows come only where their sources are read: the count is the most it starts with.
    expect(
      gallery.getByText(
        'The database starts with up to 2 rows: some come only where their sources are read.',
      ),
    ).toBeVisible()
    await user.click(gallery.getByRole('button', { name: /Customize/ }))

    const dialog = within(screen.getByRole('dialog', { name: 'Customize project' }))
    const plan = within(dialog.getByRole('region', { name: 'Will be created' }))
    expect(plan.getByText('Welcome new clients')).toBeVisible()
    await user.click(dialog.getByRole('checkbox', { name: /Automations of the project/ }))
    expect(plan.queryByText('Welcome new clients')).toBeNull()
    await user.type(dialog.getByRole('textbox', { name: 'Project name' }), 'Riva')
    await user.click(dialog.getByRole('button', { name: 'Create project' }))
    await waitFor(() => expect(post).toHaveBeenCalledOnce())
    expect(post.mock.calls[0]?.[1]).toMatchObject({
      body: { template: { id: studio.id, skip: ['automations'] } },
    })
  })

  it('updates the plan as parts are left out and sends them with the template', async () => {
    const user = userEvent.setup()
    open()
    const gallery = within(screen.getByRole('dialog', { name: 'New project from a template' }))
    expect(gallery.getByRole('button', { name: /Client project/, pressed: true })).toBeVisible()
    await user.click(gallery.getByRole('button', { name: /Product release/ }))
    expect(gallery.getByRole('heading', { name: 'Product release' })).toBeVisible()
    await user.click(gallery.getByRole('button', { name: /Client project/ }))
    await user.click(gallery.getByRole('button', { name: /Customize/ }))

    const dialog = within(screen.getByRole('dialog', { name: 'Customize project' }))
    expect(dialog.getByRole('radio', { name: /Only people you add/ })).toBeChecked()
    const plan = within(dialog.getByRole('region', { name: 'Will be created' }))
    expect(plan.getByText('Meeting notes')).toBeVisible()
    expect(dialog.getByRole('checkbox', { name: /Project one-pager/ })).toBeDisabled()
    await user.click(dialog.getByRole('checkbox', { name: /Meeting notes/ }))
    expect(plan.queryByText('Meeting notes')).toBeNull()
    await user.click(dialog.getByRole('checkbox', { name: /^Decisions/ }))
    expect(plan.queryByText('All decisions')).toBeNull()
    expect(dialog.getByRole('checkbox', { name: /notify the decision maker/ })).toBeDisabled()

    await user.type(dialog.getByRole('textbox', { name: 'Project name' }), 'Riva')
    await user.click(dialog.getByRole('button', { name: 'Create project' }))
    await waitFor(() =>
      expect(post).toHaveBeenCalledExactlyOnceWith('/api/v1/workspaces/{workspace_id}/projects', {
        params: { path: { workspace_id: 'w1' } },
        body: {
          name: 'Riva',
          visibility: 'private',
          default_level_rank: 10,
          fact_review_mode: 'auto',
          template: { id: 'client', language: 'en', skip: ['meeting-notes', 'database'] },
        },
      }),
    )
  })

  it('opens each part of the template to show what it contains', async () => {
    const user = userEvent.setup()
    open()
    const preview = within(screen.getByRole('region', { name: 'Client project' }))
    const sections = preview.getByText('Sections: Goal, Scope.')
    expect(sections).not.toBeVisible()
    await user.click(preview.getByText('Project one-pager'))
    expect(sections).toBeVisible()
    expect(preview.getByText('The page starts empty.')).not.toBeVisible()

    await user.click(preview.getByText('Decisions'))
    expect(preview.getByText('Fields: Decision, Status, Review date.')).toBeVisible()
    expect(preview.getByText('Status options: Proposed, Decided, Superseded.')).toBeVisible()
    // Each view shows the icon of its layout.
    expect(preview.getByText('To review').parentElement?.querySelector('svg')).toHaveClass(
      'lucide-list',
    )
    await user.click(preview.getByText('To review'))
    expect(preview.getAllByText('List view.')[0]).toBeVisible()
    expect(
      preview.getByText('Shows only the rows where Review date is on or before “Today”.'),
    ).toBeVisible()
    await user.click(preview.getByText('Settled'))
    expect(
      preview.getByText('Shows only the rows where Status is any of “Decided”, “Superseded”.'),
    ).toBeVisible()
    await user.click(preview.getByText('On the review date, notify the decision maker.'))
    expect(preview.getByText(/Created paused/)).toBeVisible()
  })

  it('says that a database built from other content may come whole', async () => {
    const user = userEvent.setup()
    const [clients] = studio.databases ?? []
    // The plan shows the table it starts as where its sources are not read.
    const derived: Template = {
      ...studio,
      databases: [{ ...clients!, title: '', rows: 0, estimate: false, conditional: true }],
    }
    open(undefined, [derived])
    const gallery = within(screen.getByRole('dialog', { name: 'New project from a template' }))
    await user.click(gallery.getByRole('button', { name: /Studio kit/ }))
    await user.click(gallery.getByText('Untitled'))
    expect(
      gallery.getByText(
        'Built from other content: where the people of the new project read its sources, it ' +
          'comes with its own fields, views and rows; elsewhere, as this plain table.',
      ),
    ).toBeVisible()
    expect(gallery.queryByText('The database starts with no rows.')).toBeNull()
  })

  it('shows every condition of a saved view filter, groups and ranges included', async () => {
    const user = userEvent.setup()
    const leaf = { options: [], value: null, end: null, literal_value: false, literal_end: false }
    const [clients] = studio.databases ?? []
    const filtered: Template = {
      ...studio,
      databases: [
        {
          ...clients!,
          views: [
            {
              name: 'Coming leads',
              layout: 'table',
              group: null,
              date: null,
              filter: {
                join: 'and',
                conditions: [
                  { ...leaf, field: 'Stage', operator: 'is_any_of', options: ['Lead'] },
                  {
                    join: 'or',
                    conditions: [
                      {
                        ...leaf,
                        field: 'Due',
                        operator: 'between',
                        value: 'today',
                        end: '2026-12-31',
                        literal_end: true,
                      },
                      // Text that reads as a keyword is matched as it is written.
                      {
                        ...leaf,
                        field: 'Name',
                        operator: 'contains',
                        value: 'today',
                        literal_value: true,
                      },
                    ],
                  },
                ],
              },
            },
          ],
        },
      ],
    }
    open(undefined, [filtered])
    const gallery = within(screen.getByRole('dialog', { name: 'New project from a template' }))
    await user.click(gallery.getByRole('button', { name: /Studio kit/ }))
    await user.click(gallery.getByText('Coming leads'))
    expect(
      gallery.getByText(
        'Shows only the rows where Stage is any of “Lead” and (Due is between “Today” and ' +
          '“2026-12-31” or Name contains “today”).',
      ),
    ).toBeVisible()
    // Only the keyword is translated: the text stays as the filter matches it.
    await act(() => i18n.changeLanguage('it'))
    expect(gallery.getByText(/«Oggi» e «2026-12-31» .* contiene «today»/)).toBeVisible()
  })

  it('creates the project once when Enter is pressed again while it is being created', async () => {
    let finish: (value: unknown) => void = () => {}
    post.mockReturnValue(new Promise((resolve) => (finish = resolve)))
    const user = userEvent.setup()
    open()
    await user.click(screen.getByRole('button', { name: /Customize/ }))
    const dialog = within(screen.getByRole('dialog', { name: 'Customize project' }))
    await user.type(dialog.getByRole('textbox', { name: 'Project name' }), 'Riva{Enter}')
    await waitFor(() =>
      expect(dialog.getByRole('button', { name: 'Create project' })).toBeDisabled(),
    )
    await user.keyboard('{Enter}')
    await user.keyboard('{Enter}')
    expect(post).toHaveBeenCalledOnce()
    finish({
      data: { id: 'p1', slug: 'riva', name: 'Riva' },
      response: new Response(null, { status: 201 }),
    })
    await waitFor(() =>
      expect(dialog.getByRole('button', { name: 'Create project' })).toBeEnabled(),
    )
    expect(post).toHaveBeenCalledOnce()
  })

  it('keeps the chosen template when the language changes while customizing', async () => {
    const user = userEvent.setup()
    open()
    await user.click(screen.getByRole('button', { name: /Customize/ }))
    get.mockResolvedValue({
      data: [{ ...client, name: 'Progetto cliente' }, release],
      response: new Response(null, { status: 200 }),
    })
    await act(() => i18n.changeLanguage('it'))
    expect(get).toHaveBeenCalledWith(
      '/api/v1/workspaces/{workspace_id}/project-templates',
      expect.objectContaining({ params: expect.objectContaining({ query: { language: 'it' } }) }),
    )
    expect(await screen.findByText('Da Progetto cliente')).toBeVisible()
    await user.type(screen.getByRole('textbox', { name: 'Nome del progetto' }), 'Riva{Enter}')
    await waitFor(() => expect(post).toHaveBeenCalledOnce())
    expect(post.mock.calls[0]?.[1]).toMatchObject({
      body: { name: 'Riva', template: { id: 'client', language: 'it', skip: [] } },
    })
  })

  it('waits for the plan before creating when the translated templates fail to load', async () => {
    const user = userEvent.setup()
    open()
    await user.click(screen.getByRole('button', { name: /Customize/ }))
    get.mockRejectedValue(new Error('offline'))
    await act(() => i18n.changeLanguage('it'))
    const dialog = within(screen.getByRole('dialog', { name: 'Personalizza progetto' }))
    expect(await dialog.findByRole('alert')).toBeVisible()
    await user.type(dialog.getByRole('textbox', { name: 'Nome del progetto' }), 'Riva{Enter}')
    expect(dialog.getByRole('button', { name: 'Crea progetto' })).toBeDisabled()
    expect(post).not.toHaveBeenCalled()

    // While the retry is pending, the English plan is back on screen but is not the one sent.
    let load: (value: unknown) => void = () => {}
    get.mockReturnValue(new Promise((resolve) => (load = resolve)))
    await user.click(dialog.getByRole('button', { name: 'Riprova' }))
    expect(await dialog.findByText('Da Client project')).toBeVisible()
    expect(dialog.getByRole('button', { name: 'Crea progetto' })).toBeDisabled()
    await user.type(dialog.getByRole('textbox', { name: 'Nome del progetto' }), '{Enter}')
    expect(post).not.toHaveBeenCalled()

    await act(async () =>
      load({
        data: [{ ...client, name: 'Progetto cliente' }, release],
        response: new Response(null, { status: 200 }),
      }),
    )
    expect(await dialog.findByText('Da Progetto cliente')).toBeVisible()
    await user.click(dialog.getByRole('button', { name: 'Crea progetto' }))
    await waitFor(() => expect(post).toHaveBeenCalledOnce())
    expect(post.mock.calls[0]?.[1]).toMatchObject({
      body: { name: 'Riva', template: { id: 'client', language: 'it', skip: [] } },
    })
  })

  it('refreshes the database list only when the project starts with a database', async () => {
    const user = userEvent.setup()
    const queries = open()
    const invalidate = vi.spyOn(queries, 'invalidateQueries')
    await user.click(screen.getByRole('button', { name: /Customize/ }))
    await user.type(screen.getByRole('textbox', { name: 'Project name' }), 'Riva{Enter}')
    await waitFor(() =>
      expect(invalidate).toHaveBeenCalledWith({ queryKey: databaseKeys.list(workspace.id) }),
    )
    invalidate.mockClear()

    await user.click(screen.getByRole('button', { name: 'Back' }))
    await user.click(screen.getByRole('button', { name: /Product release/ }))
    await user.click(screen.getByRole('button', { name: /Customize/ }))
    await user.click(screen.getByRole('button', { name: 'Create project' }))
    await waitFor(() => expect(post).toHaveBeenCalledTimes(2))
    await waitFor(() =>
      expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.projects(workspace.id) }),
    )
    expect(invalidate).not.toHaveBeenCalledWith({ queryKey: databaseKeys.list(workspace.id) })
  })

  it('keeps the audience chosen for a blank project when going back to it', async () => {
    const user = userEvent.setup()
    open()
    await user.click(screen.getByRole('button', { name: 'Blank project' }))
    expect(screen.getByRole('radio', { name: /Everyone in Acme/ })).toBeChecked()
    await user.click(screen.getByRole('radio', { name: /Only people you add/ }))
    await user.click(screen.getByRole('button', { name: 'Back' }))
    await user.click(screen.getByRole('button', { name: 'Blank project' }))
    expect(screen.getByRole('radio', { name: /Only people you add/ })).toBeChecked()

    // A template is a new draft and starts from its own default.
    await user.click(screen.getByRole('radio', { name: /Everyone in Acme/ }))
    await user.click(screen.getByRole('button', { name: 'Back' }))
    await user.click(screen.getByRole('button', { name: /Customize/ }))
    expect(screen.getByRole('radio', { name: /Only people you add/ })).toBeChecked()
  })

  it('keeps the choices sent on screen and locked while the project is created', async () => {
    let finish: (value: unknown) => void = () => {}
    post.mockReturnValue(new Promise((resolve) => (finish = resolve)))
    const user = userEvent.setup()
    const queries = open()
    const invalidate = vi.spyOn(queries, 'invalidateQueries')
    await user.click(screen.getByRole('button', { name: /Customize/ }))
    await user.click(screen.getByRole('radio', { name: /Everyone in Acme/ }))
    await user.type(screen.getByRole('textbox', { name: 'Project name' }), 'Riva{Enter}')
    await waitFor(() => expect(post).toHaveBeenCalledOnce())
    expect(post.mock.calls[0]?.[1]).toMatchObject({
      body: { visibility: 'workspace', template: { id: 'client', skip: [] } },
    })
    // The configuration cannot change while the request is pending, so the plan stays the one sent.
    const audience = screen.getByRole('radio', { name: /Everyone in Acme/ })
    const decisions = screen.getByRole('checkbox', { name: /^Decisions/ })
    for (const control of [
      audience,
      screen.getByRole('radio', { name: /Only people you add/ }),
      decisions,
      screen.getByRole('textbox', { name: 'Project name' }),
      screen.getByRole('combobox'),
    ]) {
      expect(control.closest('[inert]')).toHaveAttribute('aria-busy', 'true')
    }
    expect(audience).toBeChecked()
    expect(decisions).toBeChecked()
    expect(screen.getByRole('region', { name: 'Will be created' })).toHaveTextContent(
      'Workspace project',
    )
    finish({
      data: { id: 'p1', slug: 'riva', name: 'Riva' },
      response: new Response(null, { status: 201 }),
    })
    await waitFor(() =>
      expect(invalidate).toHaveBeenCalledWith({ queryKey: databaseKeys.list(workspace.id) }),
    )
  })

  it('cannot be dismissed while the project is being created', async () => {
    let finish: (value: unknown) => void = () => {}
    post.mockReturnValue(new Promise((resolve) => (finish = resolve)))
    const onOpenChange = vi.fn()
    const user = userEvent.setup()
    open(onOpenChange)
    await user.click(screen.getByRole('button', { name: /Customize/ }))
    await user.click(screen.getByRole('checkbox', { name: /^Decisions/ }))
    await user.type(screen.getByRole('textbox', { name: 'Project name' }), 'Riva{Enter}')
    await waitFor(() => expect(post).toHaveBeenCalledOnce())
    const dialog = screen.getByRole('dialog', { name: 'Customize project' })
    expect(within(dialog).queryByRole('button', { name: 'Close' })).toBeNull()
    await user.keyboard('{Escape}')
    fireEvent.pointerDown(document.body)
    expect(onOpenChange).not.toHaveBeenCalled()
    expect(dialog).toBeVisible()
    expect(screen.getByRole('textbox', { name: 'Project name' })).toHaveValue('Riva')
    expect(screen.getByRole('checkbox', { name: /^Decisions/ })).not.toBeChecked()
    expect(screen.getByRole('region', { name: 'Will be created' })).not.toHaveTextContent(
      'Decisions',
    )
    // A failed request gives the way out back.
    finish({ error: { detail: 'Nope' }, response: new Response(null, { status: 500 }) })
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Close' })).toBeVisible())
    await user.keyboard('{Escape}')
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('creates a blank project without a template', async () => {
    const user = userEvent.setup()
    open()
    await user.click(screen.getByRole('button', { name: 'Blank project' }))
    const dialog = within(screen.getByRole('dialog', { name: 'New project' }))
    expect(dialog.queryByRole('region', { name: 'Will be created' })).toBeNull()
    await user.type(dialog.getByRole('textbox', { name: 'Project name' }), 'Riva')
    await user.click(dialog.getByRole('button', { name: 'Create project' }))
    await waitFor(() => expect(post).toHaveBeenCalledOnce())
    expect(post.mock.calls[0]?.[1]).toMatchObject({
      body: { name: 'Riva', visibility: 'workspace', template: null },
    })
  })
})
