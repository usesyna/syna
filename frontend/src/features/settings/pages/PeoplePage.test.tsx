import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Me, Workspace } from '@/api/hooks'
import { queryKeys } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import PeoplePage from './PeoplePage'

const workspace = {
  id: 'w1',
  slug: 'acme',
  name: 'Acme',
  kind: 'company',
  time_zone: 'Europe/Rome',
  role: 'owner',
  clearance_rank: 30,
  duties: [] as string[],
  role_needed: {},
} as Workspace

const project = (id: string, name: string, visibility = 'workspace') => ({
  id,
  workspace_id: 'w1',
  name,
  slug: id,
  icon: null,
  visibility,
  archived: false,
  is_default: id === 'p1',
  default_level_rank: 10,
  role: 'editor',
})
const projects = [
  project('p1', 'Studio'),
  project('p2', 'Design'),
  project('p3', 'Contracts', 'private'),
]
const levels = [
  { id: 'l0', name: 'Open', rank: 0, color: '#111111' },
  { id: 'l1', name: 'Team', rank: 10, color: '#222222' },
  { id: 'l2', name: 'Secret', rank: 30, color: '#333333' },
]
const person = (user_id: string, name: string, role: string) => ({
  user_id,
  name,
  avatar_url: null,
  email: `${user_id}@acme.com`,
  role,
  clearance_rank: role === 'owner' ? 30 : 10,
  status: 'active',
  account_active: true,
  all_projects: true,
  duties: [] as string[],
  joined_at: '2026-01-01T00:00:00Z',
})

const luca = {
  id: 'i1',
  email: 'luca@partner.example',
  role: 'editor',
  clearance_rank: 10,
  projects: [],
  all_projects: true,
  conversation_ids: [],
  invited_by_name: 'Ada Neri',
  created_at: '2026-01-01T00:00:00Z',
  expires_at: '2026-01-08T00:00:00Z',
}

const group = (all: boolean) => ({
  id: 'g1',
  name: 'Vendite',
  mention: 'vendite',
  people: [
    { user_id: 'bob', name: 'Bob Rossi', is_responsible: true, ends_on: null, has_access: true },
  ],
  role: null,
  clearance_rank: null,
  projects: [],
  revision: 'r1',
  adds: true,
  hidden_projects: 0,
  allows: [] as string[],
  people_duty_adds: all ? false : null,
  manages: all ? 'all' : 'people',
})
const gain = {
  people: 1,
  confirm: 'shown',
  effects: [
    {
      gains: true,
      what: 'project',
      project_id: 'p3',
      project_name: 'Contracts',
      role: 'viewer',
      clearance_rank: null,
      action: null,
      user_ids: ['bob'],
    },
  ],
}

interface Sent {
  method: string
  path: string
  body: unknown
  search?: string
}

function show({
  role = 'owner',
  path = '/people',
  limited = false,
  guest = false,
  grouped = false,
  meanwhile = false,
  ending = false,
  refuse,
  assigned,
  duties = [],
  charged = [],
}: {
  role?: Workspace['role']
  path?: string
  limited?: boolean
  guest?: boolean
  /** With a group, Bob in charge of it; one that opens Contracts. */
  grouped?: boolean | 'opening'
  /** Somebody puts Cy in the group just before the first save. */
  meanwhile?: boolean
  /** With where each access comes from, and its end. */
  ending?: boolean
  /** The code every change is refused with. */
  refuse?: string
  /** Someone invited, with this many rows assigned. */
  assigned?: number
  duties?: Workspace['duties']
  /** The duties Bob has. */
  charged?: string[]
} = {}) {
  const sent: Sent[] = []
  const asked: string[] = []
  let late = false
  const members = [
    person('ada', 'Ada Neri', 'owner'),
    { ...person('bob', 'Bob Rossi', 'editor'), all_projects: !limited, duties: charged },
    person('cy', 'Cy Verdi', 'viewer'),
    ...(guest ? [person('gina', 'Gina Blu', 'guest')] : []),
  ]
  const me = role === 'owner' ? 'ada' : 'bob'
  const seen = (id: string, added: boolean) => ({
    project_id: id,
    role: 'editor',
    added,
    own_role: null,
  })
  const answer = async (request: Request): Promise<unknown> => {
    const { pathname, search } = new URL(request.url)
    if (request.method !== 'GET') {
      const text = await request.text()
      const body = text ? JSON.parse(text) : null
      sent.push({ method: request.method, path: pathname, body, ...(search && { search }) })
      if (pathname.endsWith('/invites/preview'))
        return {
          role: 'viewer',
          clearance_rank: 10,
          projects: [
            ...(body.projects as { project_id: string }[]).map((one) => ({ ...one, role: null })),
            { project_id: 'p3', role: body.is_external ? 'editor' : 'admin' },
          ],
          hidden_projects: 0,
          full_group_ids: [],
        }
      if (pathname.endsWith('/preview')) return gain
      if (!pathname.endsWith('/bulk')) return {}
      return {
        skipped: [],
        invites: (body.emails as string[]).map((email) => ({
          id: email,
          email,
          link: `https://syna.test/invite/${email}`,
          emailed: false,
          created_at: '2026-01-01T00:00:00Z',
          expires_at: '2026-01-08T00:00:00Z',
        })),
      }
    }
    asked.push(pathname)
    if (assigned !== undefined && pathname.endsWith('/invites')) return [luca]
    if (pathname.endsWith('/assignments')) return { count: assigned }
    if (pathname.endsWith('/projects')) return projects
    if (pathname.endsWith('/levels')) return levels
    if (pathname.endsWith('/w1/groups')) {
      const projects = grouped === 'opening' ? [{ project_id: 'p3', role: 'editor' }] : []
      const one = { ...group(role === 'owner'), projects }
      const cy = { ...one.people[0]!, user_id: 'cy', name: 'Cy Verdi', is_responsible: false }
      if (late) Object.assign(one, { people: [...one.people, cy], revision: 'r2' })
      return grouped ? [one] : []
    }
    if (pathname.endsWith('/members')) return members
    if (pathname.endsWith('/access'))
      return {
        projects,
        members: members.map((member) => ({
          ...member,
          groups: ending ? [] : undefined,
          projects:
            member.role === 'owner'
              ? projects.map((one) => seen(one.id, false))
              : member.all_projects
                ? [seen('p1', false), seen('p2', false)]
                : [seen('p2', true)],
        })),
      }
    if (pathname.endsWith('/settings') || pathname.endsWith('/rules'))
      return { guests: 'off', require_two_step: false }
    if (pathname.endsWith('/instance')) return { capabilities: [] }
    return []
  }
  vi.stubGlobal('fetch', async (input: Request) => {
    if (meanwhile && !late && input.method === 'PUT') {
      late = true
      return Response.json({ code: 'group.changed', detail: '' }, { status: 409 })
    }
    const body = await answer(input)
    return refuse && input.method !== 'GET'
      ? Response.json({ code: refuse, detail: refuse }, { status: 409 })
      : Response.json(body)
  })
  const current = { ...workspace, role, duties }
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  client.setQueryData<Me>(queryKeys.me, {
    user: { id: me, name: me, two_step_enabled: true, has_password: true },
    workspaces: [current],
  } as Me)
  const router = createMemoryRouter(
    [
      {
        path: '*',
        element: (
          <ShellPageContext.Provider value={{ workspace: current } as never}>
            <PeoplePage />
          </ShellPageContext.Provider>
        ),
      },
    ],
    { initialEntries: [path] },
  )
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <Toaster>
          <RouterProvider router={router} />
        </Toaster>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  /** The groups are read again, with Cy put in by somebody else. */
  const reread = () => {
    late = true
    return client.invalidateQueries({ queryKey: ['workspaces', 'w1', 'groups'] })
  }
  return { sent, asked, router, reread }
}

const box = (name: string) => screen.findByRole('checkbox', { name })

beforeEach(async () => {
  await i18n.changeLanguage('it')
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('invites somebody into only the projects chosen, and says so before', async () => {
  const user = userEvent.setup()
  const { sent, router } = show({ path: '/people?invite=1' })
  const answer = await screen.findByRole('group', { name: 'Cosa vedrà' })
  expect(answer).toHaveTextContent('Chi inviti aprirà i 2 progetti aperti a tutti')

  await user.type(screen.getByRole('textbox', { name: 'Email' }), 'marta.villa@acme.com')
  await user.click(screen.getByRole('radio', { name: 'Solo quelli che scelgo' }))
  expect(answer).toHaveTextContent('Marta per ora non vedrà nessun progetto.')

  // Nobody is invited to see nothing.
  await user.click(screen.getByRole('button', { name: "Manda l'invito" }))
  expect(within(answer).getByRole('alert')).toHaveTextContent('Scegli almeno un progetto')
  expect(sent).toEqual([])

  await user.click(await box('Design'))
  expect(answer).toHaveTextContent('Marta aprirà solo Design, e potrà scrivere.')
  expect(answer).toHaveTextContent('Non vedrà Studio né Contracts')

  await user.click(screen.getByRole('button', { name: "Manda l'invito" }))
  expect(await screen.findByText('Invito pronto')).toBeInTheDocument()
  expect(sent[0]?.body).toEqual({
    emails: ['marta.villa@acme.com'],
    role: 'editor',
    clearance_rank: 10,
    all_projects: false,
    projects: [{ project_id: 'p2', role: null }],
    group_ids: [],
    is_external: false,
  })
  await user.keyboard('{Escape}')
  await waitFor(() => expect(router.state.location.search).toBe(''))
})

it('invites who manages without a choice of projects', async () => {
  const user = userEvent.setup()
  const { sent } = show({ path: '/people?invite=1' })
  await user.type(await screen.findByRole('textbox', { name: 'Email' }), 'dan@acme.com')
  await user.click(await screen.findByRole('radio', { name: 'Amministrare' }))
  expect(screen.queryByRole('radio', { name: 'Solo quelli che scelgo' })).toBeNull()
  await user.click(screen.getByRole('button', { name: "Manda l'invito" }))
  await screen.findByText('Invito pronto')
  expect(sent[0]?.body).toMatchObject({ role: 'admin', all_projects: true, projects: [] })
})

it('names an address that is wrong and somebody already here', async () => {
  const user = userEvent.setup()
  show({ path: '/people?invite=1' })
  const field = await screen.findByRole('textbox', { name: 'Email' })
  await user.type(field, 'marta')
  await user.tab()
  expect(await screen.findByText('«marta» non sembra un indirizzo email.')).toBeInTheDocument()
  await user.clear(field)
  await user.type(field, 'bob@acme.com')
  await user.tab()
  expect(await screen.findByText('Bob Rossi è già in Acme.')).toBeInTheDocument()
})

it('limits a person to some projects, and takes it back', async () => {
  const user = userEvent.setup()
  const { sent } = show({ path: '/people?open=person:bob' })
  await user.click(await screen.findByRole('radio', { name: 'Solo quelli che scelgo' }))
  // Everything seen today starts ticked.
  expect(await box('Studio')).toBeChecked()
  expect(await box('Contracts')).not.toBeChecked()
  await user.click(await box('Studio'))
  expect(screen.getByText('Bob non vedrà più Studio.')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Salva' }))
  await waitFor(() =>
    expect(sent).toEqual([
      {
        method: 'PATCH',
        path: '/api/v1/workspaces/w1/members/bob',
        body: {
          all_projects: false,
          projects: [{ project_id: 'p2', role: null }],
          before: { all_projects: true, projects: [], open_projects: ['p1', 'p2'] },
        },
      },
    ]),
  )
  await user.click((await screen.findAllByRole('button', { name: 'Annulla' }))[0]!)
  await waitFor(() =>
    expect(sent[1]?.body).toEqual({
      all_projects: true,
      projects: [],
      before: { all_projects: false, projects: [{ project_id: 'p2', role: null }] },
    }),
  )
})

it('starts again when somebody else changed the projects meanwhile', async () => {
  const user = userEvent.setup()
  show({ path: '/people?open=person:bob', limited: true, refuse: 'member.projects_changed' })
  await user.click(await box('Studio'))
  await user.click(screen.getByRole('button', { name: 'Salva' }))
  expect((await screen.findAllByText(/Qualcuno ha cambiato nel frattempo/)).length).toBeGreaterThan(
    0,
  )
  // The choice made on the old projects is gone.
  expect(await box('Studio')).not.toBeChecked()
  expect(await box('Design')).toBeChecked()
})

it('suspends and removes a guest, asking first', async () => {
  const user = userEvent.setup()
  const { sent } = show({ path: '/people?open=ws.guests', guest: true })
  await user.click(await screen.findByRole('button', { name: 'Sospendi Gina Blu' }))
  const question = await screen.findByRole('dialog')
  expect(sent).toEqual([])
  await user.click(within(question).getByRole('button', { name: 'Sospendi' }))
  await waitFor(() =>
    expect(sent[0]).toMatchObject({
      path: '/api/v1/workspaces/w1/members/gina',
      body: { status: 'suspended' },
    }),
  )
  await user.click(screen.getByRole('button', { name: 'Rimuovi Gina Blu' }))
  await user.click(
    within(await screen.findByRole('dialog')).getByRole('button', { name: 'Togli dallo spazio' }),
  )
  await waitFor(() => expect(sent[1]?.method).toBe('DELETE'))
})

it('opens all the projects again to who had only some', async () => {
  const user = userEvent.setup()
  const { sent } = show({ path: '/people?open=person:bob', limited: true })
  expect(await screen.findByText('solo 1 progetto')).toBeInTheDocument()
  await user.click(screen.getByRole('radio', { name: 'Tutti quelli aperti a tutti' }))
  await user.click(screen.getByRole('button', { name: 'Salva' }))
  await waitFor(() => expect(sent[0]?.body).toMatchObject({ all_projects: true, projects: [] }))
})

it('never saves a person without projects', async () => {
  const user = userEvent.setup()
  show({ path: '/people?open=person:bob', limited: true })
  await user.click(await box('Design'))
  expect(screen.getByText(/altrimenti Bob non vede niente/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Salva' })).toBeNull()
})

it('asks before somebody manages the workspace', async () => {
  const user = userEvent.setup()
  const { sent } = show({ path: '/people?open=person:bob' })
  await user.click(await screen.findByRole('radio', { name: 'Amministra' }))
  const question = await screen.findByRole('dialog')
  expect(question).toHaveTextContent('aprire anche Contracts')
  expect(sent).toEqual([])
  await user.click(within(question).getByRole('button', { name: 'Sì, amministra' }))
  await waitFor(() => expect(sent[0]?.body).toEqual({ role: 'admin' }))
})

it('says by project why somebody cannot be taken out, and adds the others', async () => {
  const user = userEvent.setup()
  const { sent } = show({ path: '/people?view=projects' })
  await user.click(await screen.findByRole('button', { name: /Design/ }))
  expect(screen.getAllByText('Vede tutti i progetti aperti')).toHaveLength(2)
  expect(screen.queryByRole('button', { name: /^Togli/ })).toBeNull()
  await user.click(screen.getByRole('button', { name: /^Contracts/ }))
  await user.click(screen.getByRole('button', { name: 'Aggiungi Bob Rossi a Contracts' }))
  await waitFor(() =>
    expect(sent[0]).toMatchObject({
      path: '/api/v1/projects/p3/members',
      body: { user_id: 'bob', role: null },
    }),
  )
})

it('shows who manages nothing only names, and their own projects', async () => {
  const { asked } = show({ role: 'editor', path: '/people?open=person:bob&invite=1' })
  expect(await screen.findByText('Quali progetti vedi')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Lascia lo spazio' })).toBeInTheDocument()
  expect(screen.getByText('Cy Verdi')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Cy Verdi/ })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Invita qualcuno' })).toBeNull()
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.queryByRole('radio')).toBeNull()
  // The server refuses these to them.
  expect(asked.filter((path) => /(access|invites|w1\/settings)$/.test(path))).toEqual([])
})

it('asks what becomes of what is assigned to somebody before withdrawing the invite', async () => {
  const user = userEvent.setup()
  const { sent } = show({ assigned: 12 })
  const line = await screen.findByRole('button', { name: /luca@partner.example/ })
  expect(line).toHaveTextContent('scaduto')
  await user.click(line)
  await user.click(await screen.findByRole('button', { name: "Ritira l'invito" }))
  const dialog = await screen.findByRole('dialog', { name: "Ritirare l'invito?" })
  const choice = await within(dialog).findByRole('combobox', { name: /assegnate 12 cose/ })
  const confirm = within(dialog).getByRole('button', { name: 'Ritira' })
  expect(confirm).toBeDisabled()
  expect(dialog).toHaveTextContent('anche quelli che non puoi aprire')
  await user.selectOptions(choice, 'Bob Rossi')
  await user.click(confirm)
  await waitFor(() =>
    expect(sent).toEqual([
      {
        method: 'DELETE',
        path: '/api/v1/workspaces/w1/invites/i1',
        body: null,
        search: '?reassign_to=bob',
      },
    ]),
  )
})

it('withdraws at once an invite nothing is assigned to', async () => {
  const user = userEvent.setup()
  const { sent } = show({ assigned: 0 })
  await user.click(await screen.findByRole('button', { name: /luca@partner.example/ }))
  await user.click(await screen.findByRole('button', { name: "Ritira l'invito" }))
  const dialog = await screen.findByRole('dialog', { name: "Ritirare l'invito?" })
  expect(within(dialog).queryByRole('combobox')).toBeNull()
  const confirm = within(dialog).getByRole('button', { name: 'Ritira' })
  await waitFor(() => expect(confirm).toBeEnabled())
  await user.click(confirm)
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]?.search).toBeUndefined()
})

it('lets who only looks after the people withdraw an invite, not pass things on', async () => {
  const user = userEvent.setup()
  show({ role: 'editor', duties: ['people'], assigned: 12 })
  await user.click(await screen.findByRole('button', { name: /luca@partner.example/ }))
  await user.click(await screen.findByRole('button', { name: "Ritira l'invito" }))
  const dialog = await screen.findByRole('dialog', { name: "Ritirare l'invito?" })
  await within(dialog).findByRole('combobox', { name: /assegnate 12 cose/ })
  expect(within(dialog).queryByRole('option', { name: /Cy Verdi/ })).toBeNull()
  expect(dialog).toHaveTextContent('Passarle a qualcuno è di chi amministra.')
})

it('says what a group will open before saving it, and sends back what was shown', async () => {
  const user = userEvent.setup()
  const { sent } = show({ path: '/people?open=group:g1', grouped: true })
  const line = (await screen.findByText('In tutto lo spazio')).closest<HTMLElement>('[data-line]')!
  await user.selectOptions(
    within(line).getByRole('combobox', { name: 'Aggiungi un progetto' }),
    'Contracts',
  )
  expect(await within(line).findByText('Bob Rossi aprirà Contracts e potrà leggere.')).toBeVisible()
  await user.click(within(line).getByRole('button', { name: 'Salva' }))
  await waitFor(() => expect(sent.some((one) => one.method === 'PUT')).toBe(true))
  expect(sent.at(-1)?.body).toMatchObject({
    projects: [{ project_id: 'p3', role: 'viewer' }],
    people: [{ user_id: 'bob', is_responsible: true, ends_on: null }],
    revision: 'r1',
    confirm: 'shown',
  })
})

it('saves a group on top of what somebody else changed meanwhile', async () => {
  const user = userEvent.setup()
  const { sent } = show({ path: '/people?open=group:g1', grouped: true, meanwhile: true })
  const line = (await screen.findByText('In tutto lo spazio')).closest<HTMLElement>('[data-line]')!
  await user.selectOptions(
    within(line).getByRole('combobox', { name: 'Aggiungi un progetto' }),
    'Contracts',
  )
  const save = () => within(line).getByRole('button', { name: 'Salva' })
  await waitFor(() => expect(save()).toBeEnabled())
  await user.click(save())
  // Refused, and nothing is put together without saying it.
  expect(await within(line).findByText(/qualcun altro ha cambiato questo gruppo/)).toBeVisible()
  expect(within(line).queryByRole('button', { name: 'Salva' })).toBeNull()
  expect(within(line).queryByText(/Non salvato/)).toBeNull()
  await user.click(within(line).getByRole('button', { name: 'Aggiungi le mie' }))
  expect(await within(line).findByText('Cy Verdi')).toBeVisible()
  await waitFor(() => expect(save()).toBeEnabled())
  await user.click(save())
  await waitFor(() => expect(sent.some((one) => one.method === 'PUT')).toBe(true))
  expect(sent.at(-1)?.body).toMatchObject({
    projects: [{ project_id: 'p3', role: 'viewer' }],
    people: [{ user_id: 'bob' }, { user_id: 'cy' }],
    revision: 'r2',
  })
})

it('leaves to who is responsible for a group only its people', async () => {
  show({ role: 'editor', path: '/people?open=group:g1', grouped: true })
  const line = (await screen.findByText('Chi ne fa parte')).closest<HTMLElement>('[data-line]')!
  expect(within(line).getByRole('combobox', { name: 'Aggiungi una persona' })).toBeVisible()
  expect(within(line).queryByText('In tutto lo spazio')).toBeNull()
  expect(within(line).queryByRole('button', { name: 'Elimina il gruppo' })).toBeNull()
  expect(within(line).queryByRole('button', { name: /^Togli Bob/ })).toBeNull()
})

it('invites an external person into a group, without a project of their own', async () => {
  const user = userEvent.setup()
  const { sent } = show({ path: '/people?invite=1', grouped: 'opening' })
  await user.type(await screen.findByRole('textbox', { name: 'Email' }), 'nora@partner.com')
  await user.click(await screen.findByRole('radio', { name: 'Solo quelli che scelgo' }))
  expect(screen.getByRole('radio', { name: 'Amministrare' })).toBeVisible()
  await user.click(screen.getByRole('checkbox', { name: 'È una persona esterna' }))
  expect(screen.queryByRole('radio', { name: 'Amministrare' })).toBeNull()
  await user.click(screen.getByRole('checkbox', { name: 'Vendite' }))
  const answer = screen.getByRole('group', { name: 'Cosa vedrà' })
  await waitFor(() => expect(answer).toHaveTextContent('aprirà solo Contracts'))
  expect(answer).toHaveTextContent('Vedrà solo le persone di quei progetti')
  await user.click(screen.getByRole('button', { name: "Manda l'invito" }))
  await waitFor(() => expect(sent.some((one) => one.path.endsWith('/bulk'))).toBe(true))
  expect(sent.find((one) => one.path.endsWith('/bulk'))?.body).toMatchObject({
    all_projects: false,
    projects: [],
    group_ids: ['g1'],
    is_external: true,
  })
})

it('says of each project what the server will let them do there', async () => {
  const user = userEvent.setup()
  show({ path: '/people?invite=1', grouped: 'opening' })
  await user.type(await screen.findByRole('textbox', { name: 'Email' }), 'marta.villa@acme.com')
  await user.click(await screen.findByRole('radio', { name: 'Solo quelli che scelgo' }))
  await user.click(await box('Design'))
  await user.click(screen.getByRole('checkbox', { name: 'Vendite' }))
  const answer = screen.getByRole('group', { name: 'Cosa vedrà' })
  await waitFor(() =>
    expect(answer).toHaveTextContent('Marta aprirà solo Design e Contracts, e potrà leggere.'),
  )
  expect(answer).toHaveTextContent('In Contracts potrà amministrare.')
})

it('keeps a draft of a group on the one it began from when the group is read again', async () => {
  const user = userEvent.setup()
  const { sent, reread } = show({ path: '/people?open=group:g1', grouped: true })
  const line = (await screen.findByText('In tutto lo spazio')).closest<HTMLElement>('[data-line]')!
  await user.type(within(line).getByRole('textbox', { name: 'Nome' }), ' Italia')
  await reread()
  expect(await within(line).findByText(/qualcun altro ha cambiato questo gruppo/)).toBeVisible()
  expect(within(line).queryByRole('button', { name: 'Salva' })).toBeNull()
  // Nothing went out saying it was made on the group of the other.
  const told = sent.map((one) => one.body as { revision?: string })
  expect(told.every((body) => body.revision === 'r1')).toBe(true)
})

it('moves an end without saying again the role, which may be another by now', async () => {
  const user = userEvent.setup()
  const { sent } = show({ path: '/people?open=person:bob', limited: true, ending: true })
  await user.click(await screen.findByRole('button', { name: 'Metti una data di fine: Design' }))
  await user.type(screen.getByLabelText('Ultimo giorno: Design'), '2036-01-31{Enter}')
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]?.body).toEqual({ ends_on: '2036-01-31' })
})

it('gives a duty only as an owner, in the line of who runs nothing', async () => {
  const user = userEvent.setup()
  const { sent } = show({ path: '/people?open=person:bob' })
  await user.click(await screen.findByRole('checkbox', { name: 'AI e costi' }))
  await waitFor(() => expect(sent[0]?.body).toEqual({ duties: ['ai'] }))
})

it('gives back the duties with the role they were lost with', async () => {
  const user = userEvent.setup()
  const { sent } = show({ path: '/people?open=person:bob', charged: ['ai'] })
  await user.click(await screen.findByRole('radio', { name: 'Amministra' }))
  await user.click(await screen.findByRole('button', { name: 'Sì, amministra' }))
  await user.click((await screen.findAllByRole('button', { name: 'Annulla' })).at(-1)!)
  await waitFor(() => expect(sent[1]?.body).toEqual({ role: 'editor', duties: ['ai'] }))
})
