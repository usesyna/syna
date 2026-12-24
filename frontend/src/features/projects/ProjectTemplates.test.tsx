import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import type { components } from '@/api/schema'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import {
  ProjectTemplatesSection,
  WorkspaceTemplatesSection,
  projectTemplateKeys,
} from './ProjectTemplates'

const call = vi.fn()
vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  const method =
    (name: string) =>
    (...args: unknown[]) =>
      call(name, ...args)
  return {
    ...actual,
    api: {
      ...actual.api,
      GET: method('GET'),
      POST: method('POST'),
      PATCH: method('PATCH'),
      DELETE: method('DELETE'),
    },
  }
})

const project = {
  id: 'p1',
  workspace_id: 'w1',
  name: 'Studio',
  slug: 'studio',
  role: 'admin',
} as Project
const kit: components['schemas']['SavedProjectTemplateOut'] = {
  id: 't1',
  name: 'Studio kit',
  description: '',
  icon: null,
  include_content: false,
  include_automations: false,
  instance_wide: false,
  source_project_id: 'p1',
  pages: 3,
  databases: 1,
  rows: 0,
  files: 0,
  automations: 0,
  skills: 0,
  updated_at: '2026-12-06T10:00:00Z',
  deleted_at: null,
}

function show(
  instanceAdmin = false,
  shown: Project = project,
  template: typeof kit | (typeof kit)[] = kit,
) {
  const queries = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false } },
  })
  queries.setQueryData(queryKeys.me, { user: { is_instance_admin: instanceAdmin } })
  queries.setQueryData(projectTemplateKeys.ofProject(project.id), [template].flat())
  render(
    <QueryClientProvider client={queries}>
      <Toaster>
        <ProjectTemplatesSection project={shown} />
      </Toaster>
    </QueryClientProvider>,
  )
}

const ok = (data: unknown) => ({ data, response: new Response(null, { status: 200 }) })

beforeEach(async () => {
  await i18n.changeLanguage('en')
  call.mockReset()
  call.mockImplementation((method: string) =>
    method === 'GET' ? Promise.resolve(ok([kit])) : Promise.resolve(ok(kit)),
  )
})

describe('the templates of a project', () => {
  it('saves the project as a template with its content when asked', async () => {
    const user = userEvent.setup()
    show()
    await user.click(screen.getByRole('button', { name: 'Save as template' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Save as template' }))
    expect(dialog.getByRole('textbox', { name: 'Template name' })).toHaveValue('Studio')
    expect(dialog.getByText(/the page tree with empty pages/)).toBeVisible()
    await user.click(dialog.getByRole('checkbox', { name: /Include content/ }))
    expect(dialog.getByText(/only what their clearance lets them read/)).toBeVisible()
    await user.click(dialog.getByRole('button', { name: 'Save template' }))
    await waitFor(() =>
      expect(call).toHaveBeenCalledWith('POST', '/api/v1/projects/{project_id}/project-templates', {
        params: { path: { project_id: 'p1' } },
        body: {
          name: 'Studio',
          description: '',
          include_content: true,
          include_automations: false,
          include_skills: false,
        },
      }),
    )
  })

  it('closes the save dialog on cancel without saving', async () => {
    const user = userEvent.setup()
    show()
    await user.click(screen.getByRole('button', { name: 'Save as template' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Save as template' }))
    await user.click(dialog.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(call).not.toHaveBeenCalledWith('POST', expect.anything(), expect.anything())
  })

  it('keeps a private project to its structure', async () => {
    const user = userEvent.setup()
    show(false, { ...project, visibility: 'private' } as Project)
    await user.click(screen.getByRole('button', { name: 'Save as template' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Save as template' }))
    expect(dialog.getByRole('checkbox', { name: /Include content/ })).toBeDisabled()
    expect(dialog.getByText(/its text and rows stay in it/)).toBeVisible()
  })

  it('lists the saved templates and deletes one', async () => {
    const user = userEvent.setup()
    show()
    expect(screen.getByText('Studio kit')).toBeVisible()
    expect(screen.getByText('Structure only · 3 pages · 1 database')).toBeVisible()
    // Only an instance admin offers a template to every workspace.
    expect(screen.queryByRole('button', { name: 'Offer to every workspace' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    await waitFor(() =>
      expect(call).toHaveBeenCalledWith('DELETE', '/api/v1/project-templates/{template_id}', {
        params: { path: { template_id: 't1' } },
      }),
    )
    expect(await screen.findByRole('button', { name: 'Undo' })).toBeVisible()
  })

  it('lets an instance admin offer a template to every workspace', async () => {
    const user = userEvent.setup()
    show(true)
    await user.click(screen.getByRole('button', { name: 'Offer to every workspace' }))
    // Nothing changes before the admin confirms, told what the other workspaces receive.
    const dialog = within(
      screen.getByRole('dialog', { name: 'Offer “Studio kit” to every workspace?' }),
    )
    expect(dialog.getByText(/The other workspaces receive its structure only/)).toBeVisible()
    expect(call).not.toHaveBeenCalledWith('PATCH', expect.anything(), expect.anything())
    await user.click(dialog.getByRole('button', { name: 'Offer to every workspace' }))
    await waitFor(() =>
      expect(call).toHaveBeenCalledWith('PATCH', '/api/v1/project-templates/{template_id}', {
        params: { path: { template_id: 't1' } },
        body: { instance_wide: true },
      }),
    )
  })

  it('does not show the failure of one offer when confirming another template', async () => {
    const user = userEvent.setup()
    const other = { ...kit, id: 't2', name: 'Field kit' }
    call.mockImplementation((method: string) =>
      method === 'PATCH'
        ? Promise.resolve({
            error: { detail: 'Nope' },
            response: new Response(null, { status: 500 }),
          })
        : Promise.resolve(ok([kit, other])),
    )
    show(true, project, [kit, other])
    const [first, second] = screen.getAllByRole('button', { name: 'Offer to every workspace' })
    await user.click(first!)
    const failed = within(
      screen.getByRole('dialog', { name: 'Offer “Studio kit” to every workspace?' }),
    )
    await user.click(failed.getByRole('button', { name: 'Offer to every workspace' }))
    expect(await failed.findByRole('alert')).toBeVisible()
    await user.keyboard('{Escape}')
    await user.click(second!)
    const fresh = within(
      screen.getByRole('dialog', { name: 'Offer “Field kit” to every workspace?' }),
    )
    expect(fresh.queryByRole('alert')).toBeNull()
  })
})

describe('a template saved with content', () => {
  it('says that other workspaces receive its structure only', async () => {
    const full = { ...kit, include_content: true, rows: 4 }
    call.mockImplementation((method: string) =>
      method === 'GET' ? Promise.resolve(ok([full])) : Promise.resolve(ok(full)),
    )
    show(true, project, full)
    const offer = screen.getByRole('button', { name: 'Offer to every workspace' })
    expect(offer).toHaveAccessibleDescription(
      'Offered to every workspace, it brings the others its structure only: page text, rows and files stay in this workspace.',
    )
  })

  it('reminds an offered template keeps its content in its workspace', () => {
    const offered = { ...kit, include_content: true, instance_wide: true }
    call.mockImplementation((method: string) =>
      method === 'GET' ? Promise.resolve(ok([offered])) : Promise.resolve(ok(offered)),
    )
    show(false, project, offered)
    expect(
      screen.getByText(
        'Other workspaces receive its structure only: page text, rows and files stay in this workspace.',
      ),
    ).toBeVisible()
    expect(screen.getByRole('button', { name: 'Keep in this workspace' })).toBeVisible()
  })
})

describe('the templates of a workspace', () => {
  it('manages a template whose project is gone, without updating it', async () => {
    const user = userEvent.setup()
    const orphan = { ...kit, id: 't2', name: 'Old kit', source_project_id: null }
    const queries = new QueryClient({
      defaultOptions: { queries: { staleTime: Infinity, retry: false } },
    })
    queries.setQueryData(queryKeys.me, { user: { is_instance_admin: false } })
    queries.setQueryData(projectTemplateKeys.ofWorkspace('w1'), [kit, orphan])
    queries.setQueryData(queryKeys.projects('w1'), [project])
    render(
      <QueryClientProvider client={queries}>
        <Toaster>
          <WorkspaceTemplatesSection workspaceId="w1" />
        </Toaster>
      </QueryClientProvider>,
    )
    const [kept, gone] = screen.getAllByRole('listitem') as [HTMLElement, HTMLElement]
    expect(within(kept).getByText(/^From Studio · Structure only/)).toBeVisible()
    expect(within(kept).getByRole('button', { name: 'Update from project' })).toBeVisible()
    expect(within(gone).getByText(/^Its project no longer exists/)).toBeVisible()
    expect(within(gone).queryByRole('button', { name: 'Update from project' })).toBeNull()
    await user.click(within(gone).getByRole('button', { name: 'Delete' }))
    await waitFor(() =>
      expect(call).toHaveBeenCalledWith('DELETE', '/api/v1/project-templates/{template_id}', {
        params: { path: { template_id: 't2' } },
      }),
    )
  })
})
