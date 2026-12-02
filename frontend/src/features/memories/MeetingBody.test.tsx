import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import type { MemoryDetail } from './api'
import { MeetingBody } from './MeetingBody'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const item = {
  id: 'meeting',
  level_rank: 10,
  body_format: 'markdown',
  body: [
    'Intro of the meeting.',
    '',
    '## Action items',
    '',
    '- [ ] Fix the export (Andrea Moretti)',
    '- [ ] Share a sample (Elena Villa)',
    '',
    '## Transcript',
    '',
    'Spoken words.',
  ].join('\n'),
} as MemoryDetail

const target = {
  id: 'tracker',
  project_id: 'project',
  title: 'Issue',
  icon: null,
  level_rank: 10,
  assignee_property_id: 'who',
  due_property_id: 'when',
  type_property_id: 'kind',
  type_options: [
    { id: 'task', name: 'Task' },
    { id: 'bug', name: 'Bug' },
  ],
}

const proposal = {
  id: 'one',
  text: 'Fix the export',
  owner_name: 'Andrea Moretti',
  user_id: 'andrea',
  done: false,
  row: null,
  created: false,
}

let queries: QueryClient
let listed: unknown[]

function show(items: unknown[], targets: unknown[] = [target]) {
  const posted: unknown[] = []
  listed = targets
  queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname.endsWith('/action-items')) {
      if (request.method === 'POST') {
        posted.push(await request.json())
        return Response.json(
          {
            rows: [
              {
                id: 'row',
                database_id: 'tracker',
                project_id: 'project',
                title: 'x',
                key: 'SYN-1',
              },
            ],
          },
          { status: 201 },
        )
      }
      return Response.json({ items, targets: listed })
    }
    if (url.pathname.endsWith('/projects')) {
      return Response.json([{ id: 'project', slug: 'team', name: 'Team engineering' }])
    }
    if (url.pathname.endsWith('/members')) {
      return Response.json([
        { user_id: 'andrea', name: 'Andrea Moretti', status: 'active' },
        { user_id: 'sara', name: 'Sara Bianchi', status: 'active' },
        { user_id: 'gone', name: 'Gone Away', status: 'suspended' },
      ])
    }
    return Response.json([])
  })
  const workspace = { id: 'workspace', slug: 'acme', kind: 'company' } as Workspace
  render(
    <MemoryRouter>
      <QueryClientProvider client={queries}>
        <ShellPageContext.Provider
          value={{
            workspace,
            setTitle: () => {},
            topBarSlots: { level: null, presence: null, actions: null },
          }}
        >
          <MeetingBody item={item} />
        </ShellPageContext.Provider>
      </QueryClientProvider>
    </MemoryRouter>,
  )
  return posted
}

it('replaces the written list with proposals and keeps the rest of the text', async () => {
  await i18n.changeLanguage('en')
  show([
    proposal,
    { ...proposal, id: 'two', text: 'Share a sample', owner_name: 'Elena Villa', user_id: null },
  ])
  expect(await screen.findByText('Fix the export')).toBeVisible()
  expect(screen.getByText('Intro of the meeting.')).toBeVisible()
  expect(screen.getByText('Spoken words.')).toBeVisible()
  // The Markdown list of the section is not shown twice.
  expect(screen.queryByText('Fix the export (Andrea Moretti)')).not.toBeInTheDocument()
  expect(screen.getByText(/Elena Villa · not a member/)).toBeVisible()
  expect(screen.getAllByRole('button', { name: 'Create issue' })).toHaveLength(2)
})

it('shows the issue a proposal became, and offers nothing for it', async () => {
  await i18n.changeLanguage('en')
  show([
    {
      ...proposal,
      created: true,
      row: {
        id: 'row',
        database_id: 'tracker',
        project_id: 'project',
        title: 'Fix',
        key: 'SYN-142',
      },
    },
  ])
  const link = await screen.findByRole('link', { name: 'SYN-142' })
  await waitFor(() => expect(link).toHaveAttribute('href', '/w/acme/p/team/pages/row'))
  expect(screen.queryByRole('button', { name: 'Create issue' })).not.toBeInTheDocument()
  // Taken care of: ticked, as the mockup shows it.
  expect(screen.getByRole('img', { name: 'Issue created' })).toBeInTheDocument()
})

it('names a row without a key by its title, cut to fit the row', async () => {
  await i18n.changeLanguage('en')
  const title = 'Send the rollout plan to Harbourline before the pilot starts next week'
  show([
    {
      ...proposal,
      created: true,
      row: { id: 'row', database_id: 'tracker', project_id: 'project', title, key: null },
    },
  ])
  const link = await screen.findByRole('link', { name: title })
  expect(link).not.toHaveClass('font-mono')
  expect(link).not.toHaveClass('shrink-0')
  expect(within(link).getByText(title)).toHaveClass('truncate')
})

it('offers no way to create without a tracker the person can edit', async () => {
  await i18n.changeLanguage('en')
  show([proposal], [])
  expect(await screen.findByText('Fix the export')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Create issue' })).not.toBeInTheDocument()
})

it('creates the row with the matched owner, a due date and a type once approved', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const posted = show([proposal])
  await user.click(await screen.findByRole('button', { name: 'Create issue' }))

  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByRole('combobox', { name: 'Assignee' })).toHaveValue('andrea')
  // A suspended member is not offered.
  expect(within(dialog).queryByRole('option', { name: 'Gone Away' })).not.toBeInTheDocument()
  const title = within(dialog).getByLabelText('Title')
  await user.clear(title)
  await user.type(title, 'Fix the CSV export')
  await user.type(within(dialog).getByLabelText('Due date'), '2026-11-27')
  await user.selectOptions(within(dialog).getByRole('combobox', { name: 'Type' }), 'bug')
  await user.click(within(dialog).getByRole('button', { name: 'Create issue' }))

  await waitFor(() => expect(posted).toHaveLength(1))
  expect(posted[0]).toEqual({
    database_id: 'tracker',
    items: [
      {
        id: 'one',
        title: 'Fix the CSV export',
        values: { who: ['andrea'], when: '2026-11-27', kind: 'bug' },
      },
    ],
  })
})

it('says when the owner of an action item is nobody of the workspace', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  show([{ ...proposal, text: 'Share a sample', owner_name: 'Elena Villa', user_id: null }])
  await user.click(await screen.findByRole('button', { name: 'Create issue' }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByText('Elena Villa is not a member of this workspace.')).toBeVisible()
  expect(within(dialog).getByRole('combobox', { name: 'Assignee' })).toHaveValue('')
})

it('keeps a long action usable and tells an ambiguous name from a stranger', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const long = 'Prepare the answer. '.repeat(20).trim()
  show([{ ...proposal, text: long, owner_name: 'Sara', user_id: null, owner_ambiguous: true }])
  expect(await screen.findByText(/Sara · several members/)).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Create issue' }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByText('Several members are called Sara. Choose one.')).toBeVisible()
  expect(within(dialog).getByLabelText('Title')).toHaveValue(long.slice(0, 255))
})

it('creates nothing when the chosen tracker leaves while the form is open', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const posted = show([proposal])
  await user.click(await screen.findByRole('button', { name: 'Create issue' }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByRole('combobox', { name: 'Tracker' })).toHaveValue('tracker')

  listed = [{ ...target, id: 'other', title: 'Other' }]
  await queries.invalidateQueries()
  expect(await within(dialog).findByText(/no longer available/)).toBeVisible()
  expect(within(dialog).getByRole('button', { name: 'Create issue' })).toBeDisabled()
  expect(posted).toHaveLength(0)
})

it('explains that no tracker is left, with a way out, when the list empties while open', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const posted = show([proposal])
  await user.click(await screen.findByRole('button', { name: 'Create issue' }))
  const dialog = await screen.findByRole('dialog')

  listed = []
  await queries.invalidateQueries()
  expect(await within(dialog).findByText('No tracker available')).toBeVisible()
  expect(within(dialog).getByText(/you need a tracker you can read and edit/)).toBeVisible()
  expect(within(dialog).queryByRole('button', { name: 'Create issue' })).not.toBeInTheDocument()
  await user.click(within(dialog).getByRole('button', { name: 'Close' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(posted).toHaveLength(0)
})
