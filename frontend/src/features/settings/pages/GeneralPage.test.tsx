import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import GeneralPage from './GeneralPage'
import { showPage, workspace } from './testPage'

// The browser tests write in the real one: a text box of the page is enough here.
vi.mock('@/features/snippets/SnippetEditor', () => ({
  default: ({ body, onChange }: { body: string; onChange: (body: string) => void }) => (
    <textarea
      aria-label="Text"
      defaultValue={body}
      onChange={(event) => onChange(event.target.value)}
    />
  ),
}))

const template = {
  id: 't1',
  name: 'Client',
  description: '',
  pages: 2,
  databases: 1,
  rows: 0,
  automations: 0,
  include_content: false,
  instance_wide: false,
  source_project_id: null,
  deleted_at: null,
}
const answers = {
  'GET instance': { capabilities: [], page_layout: 'panel' },
  'PATCH workspaces/w1': (body: unknown) => ({ ...workspace, ...(body as object) }),
  'GET workspaces/w1/project-templates/saved': [template],
  'PATCH project-templates/t1': { ...template, instance_wide: true },
  'GET workspaces/w1/page-display-overrides': { items: [], total: 2, next_cursor: null },
  'GET workspaces/w1/projects': [
    { id: 'p1', name: 'Site', slug: 'site', icon: null, page_display: { full_width: false } },
  ],
  'GET workspaces/w1/trash-summary': { members: 7 },
}

beforeEach(async () => {
  workspace.time_zone = 'Europe/Rome'
  await i18n.changeLanguage('en')
})
afterEach(() => {
  workspace.role = 'owner'
  workspace.kind = 'company'
  vi.unstubAllGlobals()
})

it('saves the name by itself and refuses an empty one', async () => {
  const user = userEvent.setup()
  const { sent } = showPage(GeneralPage, answers)
  await user.click(await screen.findByRole('button', { name: /^Name/ }))
  const field = screen.getByRole('textbox', { name: 'Name' })
  await user.clear(field)
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Give the workspace a name.')).toBeVisible()
  expect(sent).toEqual([])
  await user.type(field, 'Acme two')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(sent[0]?.body).toEqual({ name: 'Acme two' }))
})

it('changes how pages open, one thing at a time', async () => {
  const user = userEvent.setup()
  const { sent } = showPage(GeneralPage, answers)
  await user.click(await screen.findByRole('switch', { name: /Subpages at the bottom/ }))
  await waitFor(() => expect(sent[0]?.body).toEqual({ page_display: { show_subpages: false } }))
})

it('says who chose differently and asks before offering a template to everyone', async () => {
  const user = userEvent.setup()
  const { sent } = showPage(GeneralPage, answers)
  await user.click(await screen.findByRole('button', { name: /^Advanced/ }))
  expect(await screen.findByText('Site, 2 pages')).toBeVisible()
  await user.click(await screen.findByRole('button', { name: /^Project templates/ }))
  await user.click(await screen.findByRole('button', { name: 'Edit Client' }))
  await user.click(screen.getByRole('button', { name: 'Offer to all workspaces' }))
  const question = await screen.findByRole('dialog')
  expect(sent).toEqual([])
  await user.click(within(question).getByRole('button', { name: 'Offer to all' }))
  await waitFor(() => expect(sent[0]?.body).toEqual({ instance_wide: true }))
})

it('asks to delete the workspace at its own address and goes back when it is kept', async () => {
  const user = userEvent.setup()
  const { router } = showPage(GeneralPage, answers, '/settings/w/acme/general/delete')
  const dialog = await screen.findByRole('dialog', { name: 'Delete Acme?' })
  expect(within(dialog).getByRole('button', { name: 'Delete the workspace' })).toBeDisabled()
  await user.click(within(dialog).getByRole('button', { name: 'Keep it as is' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(router.state.location.pathname).toBe('/settings/w/acme/general')
})

it.each([
  ['somebody who is not an owner', { role: 'admin' }],
  ['a personal workspace', { kind: 'personal' }],
] as const)('does not open the deletion for %s', async (_, change) => {
  Object.assign(workspace, change)
  showPage(GeneralPage, answers, '/settings/w/acme/general/delete')
  expect(await screen.findByRole('button', { name: /^Name/ })).toBeVisible()
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('keeps snippets: everyone their own, admins also those of the workspace', async () => {
  const user = userEvent.setup()
  const shared = { id: 's1', scope: 'workspace', name: 'Hours', body: '9 to 18', can_edit: true }
  const own = { ...shared, id: 's2', scope: 'personal', name: 'Bye' }
  const { sent } = showPage(GeneralPage, {
    ...answers,
    'GET workspaces/w1/snippets': [own, shared],
  })
  await user.click(await screen.findByRole('button', { name: /^Snippets/ }))
  expect(screen.getByText('1 yours, 1 for everyone')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'New snippet' }))
  const dialog = await screen.findByRole('dialog')
  await user.click(within(dialog).getByRole('button', { name: 'Save' }))
  expect(within(dialog).getByText('Give the snippet a name.')).toBeVisible()
  expect(sent).toEqual([])
  await user.type(within(dialog).getByRole('textbox', { name: 'Name' }), 'Hello')
  await user.type(await within(dialog).findByRole('textbox', { name: 'Text' }), 'Hi all')
  await user.click(within(dialog).getByRole('radio', { name: /Everyone/ }))
  await user.click(within(dialog).getByRole('button', { name: 'Save' }))
  await waitFor(() =>
    expect(sent[0]?.body).toEqual({ name: 'Hello', body: 'Hi all', scope: 'workspace' }),
  )
})

it('lets a member add only snippets of their own', async () => {
  workspace.role = 'editor'
  const user = userEvent.setup()
  const shared = { id: 's1', scope: 'workspace', name: 'Hours', body: '9 to 18', can_edit: false }
  showPage(GeneralPage, { ...answers, 'GET workspaces/w1/snippets': [shared] })
  await user.click(await screen.findByRole('button', { name: /^Snippets/ }))
  expect(screen.queryByRole('button', { name: 'Edit Hours' })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'New snippet' }))
  expect(within(await screen.findByRole('dialog')).queryByRole('radio')).toBeNull()
})
