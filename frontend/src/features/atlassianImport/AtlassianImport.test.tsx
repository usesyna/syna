import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import type { AtlassianImport, Outcome, Person, Place } from './api'
import { RunPage } from './RunPage'

const workspace = {
  id: 'w',
  slug: 'lab',
  name: 'Lab',
  kind: 'company',
  role: 'admin',
  clearance_rank: 2,
} as Workspace

const place = (id: number, patch: Partial<Place> = {}): Place => ({
  id: `s${id}`,
  key: `K${id}`,
  name: `Space ${id}`,
  personal: false,
  archived: false,
  elements: 10,
  counts: { page: 10 },
  restricted: 0,
  nobody: 0,
  everyone: false,
  untold: false,
  readers_if_open: null,
  extra_if_open: null,
  readers: { total: 6, with_account: 4, without_account: 2, below_level: 1, some: 0 },
  choice: { name: `Space ${id}`, level_rank: 0, open: null },
  earlier: null,
  target: null,
  ...patch,
})

const backup = (patch: Partial<AtlassianImport> = {}, places: Place[] = [place(1)]) =>
  ({
    id: 'run',
    workspace_id: 'w',
    product: 'confluence',
    state: 'analyzed',
    created_at: '2026-12-30T10:00:00Z',
    created_by_id: 'me',
    created_by_name: 'Ada',
    finished_at: null,
    mine: true,
    can_remove: false,
    can_resume: false,
    file_name: 'backup.zip',
    size_bytes: 1000,
    reading: { timezone: null, nested_groups: null },
    progress: null,
    report: {},
    kept: {},
    error: null,
    parity: 'none',
    analysis: {
      product_version: '8.5',
      scope: 'site',
      base_url: null,
      taken_at: null,
      counts: { space: places.length, page: 1200 },
      people_counts: { total: 2, matched: 1, by_hand: 0, without_account: 1, inactive: 0 },
      places,
      groups: [],
      to_accept: [],
      looked_at: null,
      losses: [
        { code: 'page.draft', state: 'missing', count: 40, text: 'Drafts nobody published' },
        { code: 'label.as_text', state: 'changed', count: 900, text: 'Written at the end' },
      ],
    },
    ...patch,
  }) as AtlassianImport

const people: Person[] = [
  {
    id: 'u1',
    name: 'Ada L',
    username: 'ada',
    email: 'ada@example.com',
    active: true,
    user_id: 'me',
    matched_by: 'address',
  },
  {
    id: 'u2',
    name: 'Charles B',
    username: 'charles',
    email: 'c@example.org',
    active: true,
    user_id: null,
    matched_by: null,
  },
]
const member = (id: string, name: string, more: object = {}) => ({
  user_id: id,
  name,
  email: `${id}@example.com`,
  role: 'editor',
  status: 'active',
  account_active: true,
  all_projects: true,
  clearance_rank: 2,
  ...more,
})

let row: AtlassianImport
let sent: { method: string; path: string; search: URLSearchParams; body: unknown }[]
let answers: Record<string, (search: URLSearchParams) => unknown>

beforeEach(async () => {
  await i18n.changeLanguage('en')
  sent = []
  answers = {
    '/api/v1/atlassian-imports/run': () => row,
    '/api/v1/atlassian-imports/run/people': () => ({ items: people, total: people.length }),
    '/api/v1/workspaces/w/members': () => [
      member('me', 'Ada'),
      member('sara', 'Sara'),
      member('guest', 'Guest', { role: 'guest' }),
    ],
    '/api/v1/workspaces/w/levels': () => [
      { id: 'l0', rank: 0, key: 'public', name: 'Public' },
      { id: 'l1', rank: 1, key: 'internal', name: 'Internal' },
    ],
    '/api/v1/workspaces/w/projects': () => [],
  }
  vi.stubGlobal('fetch', async (request: Request) => {
    const { pathname, searchParams } = new URL(request.url)
    const body = request.method === 'GET' ? null : await request.json().catch(() => null)
    sent.push({ method: request.method, path: pathname, search: searchParams, body })
    const answer = answers[pathname]
    return answer
      ? Response.json(answer(searchParams))
      : Response.json({ detail: 'Not found' }, { status: 404 })
  })
})
afterEach(() => vi.unstubAllGlobals())

function open(value: AtlassianImport, search = '', role = workspace.role) {
  row = value
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'me', name: 'Ada' }, workspaces: [workspace] })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[`/w/lab/atlassian-import/run${search}`]}>
        <TooltipProvider>
          <ShellPageContext.Provider
            value={{
              workspace: { ...workspace, role },
              allWorkspaces: false,
              setTitle: () => {},
              topBarSlots: { actions: null, level: null, presence: null },
            }}
          >
            <Toaster>
              <Routes>
                <Route path="/w/:workspace/atlassian-import/:importId" element={<RunPage />} />
              </Routes>
            </Toaster>
          </ShellPageContext.Provider>
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
const changes = () => sent.filter(({ method }) => method === 'PATCH').map(({ body }) => body)

it('says first what comes across and what does not, the left out before the changed', async () => {
  open(backup({}, [place(1, { nobody: 7 }), place(2)]))
  const headings = await screen.findAllByRole('heading', { level: 2 })
  expect(headings.slice(0, 2).map((heading) => heading.textContent)).toEqual([
    'What comes across',
    'What does not come across as it was',
  ])
  const lost = screen.getByRole('region', { name: 'What does not come across as it was' })
  expect(
    within(lost)
      .getAllByRole('listitem')
      .map((item) => item.textContent),
  ).toEqual([
    // With what can be done about it in the source.
    expect.stringMatching(/^Pages nobody could open here.*give them a reader in Confluence.*7$/),
    'Drafts nobody published40',
    'Written at the end900',
  ])
})

it('never leaves for later what stays out, however small it is', async () => {
  const user = userEvent.setup()
  const changed = Array.from({ length: 12 }, (_, i) => ({
    code: `changed.${i}`,
    state: 'changed' as const,
    count: 900 - i,
    text: `Changed ${i}`,
  }))
  // As the server sends them: by how many, the most first.
  const losses = [
    ...changed,
    { code: 'link.not_found', state: 'missing' as const, count: 1, text: 'A link to nothing' },
  ]
  const looked_at = { converted: 12000, texts: 50000 }
  open(backup({ analysis: { ...backup().analysis!, losses, looked_at } }))
  const lost = await screen.findByRole('region', { name: 'What does not come across as it was' })
  expect(within(lost).getByText(/12,000 of 50,000 pages/)).toBeVisible()
  expect(within(lost).getAllByRole('listitem')).toHaveLength(8)
  expect(within(lost).getAllByRole('listitem')[0]).toHaveTextContent(/^A link to nothing1$/)
  await user.click(within(lost).getByRole('button', { name: 'Show all 13 reasons' }))
  expect(within(lost).getAllByRole('listitem')).toHaveLength(13)
})

it('says who will read a space, and sends the level chosen for it', async () => {
  const user = userEvent.setup()
  const readers = { total: 6, with_account: 4, without_account: 2, below_level: 1, some: 5 }
  open(backup({}, [place(1, { readers })]))
  expect(
    await screen.findByRole('button', {
      name: '3 people here will read it. 1 more read it there, and it is above their level. 5 more read only some issues: those they reported, have in charge or are named in. 2 more have no account yet.',
    }),
  ).toBeVisible()
  answers['/api/v1/atlassian-imports/run/places/s1/readers'] = () => ({
    items: [
      { id: 'u1', name: 'Ada L', user_id: 'me', below_level: false },
      { id: 'u2', name: 'Charles B', user_id: null, below_level: false },
      { id: 'u3', name: 'Mary S', user_id: 'low', below_level: true },
    ],
    total: 3,
  })
  await user.click(screen.getByRole('button', { name: /people here will read it/ }))
  const dialog = await screen.findByRole('dialog', { name: 'Who reads Space 1' })
  const [ada, charles, mary] = await within(dialog).findAllByRole('listitem')
  expect(ada).toHaveTextContent(/^Ada L$/)
  expect(charles).toHaveTextContent('No account yet')
  expect(mary).toHaveTextContent('Above their level')
  await user.keyboard('{Escape}')
  await user.selectOptions(await screen.findByRole('combobox', { name: 'Level of Space 1' }), '1')
  await waitFor(() =>
    expect(changes()).toEqual([{ places: { s1: { name: 'Space 1', level_rank: 1, open: null } } }]),
  )
})

it('leaves out a space nobody told the readers of, until the admin says it was open', async () => {
  const user = userEvent.setup()
  const untold = place(1, {
    untold: true,
    readers: { total: 0, with_account: 0, without_account: 0, below_level: 0, some: 0 },
    readers_if_open: 9,
    extra_if_open: 9,
  })
  open(backup({}, [untold]))
  expect(await screen.findByText(/does not say who read it, so it stays out/)).toBeVisible()
  // Chosen, and still nothing would come in: it is among what is lost, and on the button.
  const lost = screen.getByRole('region', { name: 'What does not come across as it was' })
  expect(within(lost).getAllByRole('listitem')[0]).toHaveTextContent(
    /^Spaces you chose that stay out.*1$/,
  )
  expect(screen.getByRole('button', { name: 'Say first who reads what you chose' })).toBeDisabled()
  // How many would read it is said before they are let in.
  expect(screen.getByText(/Opened, 9 people would\./)).toBeVisible()
  const say = screen.getByRole('checkbox', { name: /Everybody could read it there/ })
  expect(say).not.toBeChecked()
  answers['/api/v1/atlassian-imports/run'] = () => row
  row = backup({}, [
    {
      ...untold,
      readers_if_open: 2,
      extra_if_open: 2,
      choice: { name: 'Space 1', level_rank: 1, open: true },
    },
  ])
  await user.click(say)
  expect(
    await screen.findByText(
      'The whole workspace will read it: 2 people at this level. 2 of them did not read it there, as far as the backup says.',
    ),
  ).toBeVisible()
  expect(changes()).toEqual([{ places: { s1: { name: 'Space 1', level_rank: 0, open: true } } }])
  expect(screen.getByRole('button', { name: 'Import 10 pages' })).toBeEnabled()
})

it('keeps a space everybody read there for who read it, until the admin opens it', async () => {
  const user = userEvent.setup()
  const wide = place(1, { everyone: true, readers_if_open: 9, extra_if_open: 6 })
  open(backup({}, [wide]))
  const who = await screen.findByRole('combobox', { name: 'Who reads Space 1' })
  expect(who).toHaveDisplayValue('Only who read it in Confluence')
  expect(screen.getByRole('button', { name: /^3 people here will read it/ })).toBeVisible()
  row = backup({}, [{ ...wide, choice: { ...wide.choice!, open: true } }])
  await user.selectOptions(who, 'The whole workspace')
  await waitFor(() =>
    expect(changes()).toEqual([{ places: { s1: { name: 'Space 1', level_rank: 0, open: true } } }]),
  )
  expect(
    await screen.findByRole('button', {
      name: /^The whole workspace will read it: 9 people at this level\. 6 of them did not read it there/,
    }),
  ).toBeVisible()
  // Said again beside the button that starts it.
  expect(
    screen.getByText('1 space opens to the whole workspace, also to who did not read it there.'),
  ).toBeVisible()
})

it('offers to open only what everybody read there, or nobody said', async () => {
  open(backup())
  await screen.findByRole('combobox', { name: 'Level of Space 1' })
  expect(screen.queryByRole('combobox', { name: 'Who reads Space 1' })).not.toBeInTheDocument()
})

it('stays short with hundreds of spaces, and chooses those found together', async () => {
  const user = userEvent.setup()
  open(
    backup(
      {},
      Array.from({ length: 300 }, (_, index) => place(index + 1)),
    ),
  )
  const spaces = await screen.findByRole('region', { name: 'Spaces' })
  expect(within(spaces).getAllByRole('listitem')).toHaveLength(50)
  await user.click(within(spaces).getByRole('searchbox', { name: 'Find a space' }))
  await user.paste('Space 29')
  expect(within(spaces).getAllByRole('listitem')).toHaveLength(11)
  await user.click(within(spaces).getByRole('checkbox', { name: 'All 11 found' }))
  await waitFor(() => expect(changes()).toHaveLength(1))
  const { places } = changes()[0] as { places: Record<string, unknown> }
  expect(Object.keys(places)).toHaveLength(11)
  expect(new Set(Object.values(places))).toEqual(new Set([null]))
})

it('gives one level to all the spaces found', async () => {
  const user = userEvent.setup()
  open(backup({}, [place(1), place(2), place(3, { choice: null })]))
  const all = await screen.findByRole('combobox', { name: 'Level of all 2' })
  await screen.findByRole('option', { name: 'All: Internal' })
  await user.selectOptions(all, 'All: Internal')
  await waitFor(() =>
    expect(changes()).toEqual([
      {
        places: {
          s1: { name: 'Space 1', level_rank: 1, open: null },
          s2: { name: 'Space 2', level_rank: 1, open: null },
        },
      },
    ]),
  )
})

it('matches a person by hand, found by name among the members', async () => {
  const user = userEvent.setup()
  open(backup())
  const pick = await screen.findByRole('button', {
    name: 'Who Charles B is here: Keep only the name',
  })
  await user.click(pick)
  await user.type(await screen.findByRole('combobox', { name: 'Who Charles B is here' }), 'sar')
  // A guest is never offered.
  expect(within(screen.getByRole('listbox')).getAllByRole('option')).toHaveLength(1)
  await user.keyboard('{Enter}')
  await waitFor(() => expect(changes()).toEqual([{ people: { u2: 'sara' } }]))
  expect(await screen.findByRole('button', { name: 'Who Charles B is here: Sara' })).toBeVisible()
})

it('shows how far each space is while they come in', async () => {
  const target = (state: 'waiting' | 'running' | 'done') => ({
    project_id: 'p',
    state,
    skipped: null,
  })
  open(
    backup(
      {
        state: 'running',
        can_remove: true,
        progress: { phase: 'pages', place: 's2', done: 15, total: 30 },
      },
      [
        place(1, { target: target('done') }),
        place(2, { target: target('running') }),
        place(3, { target: target('waiting') }),
      ],
    ),
  )
  expect(await screen.findByRole('progressbar')).toHaveAttribute('aria-valuenow', '50')
  const spaces = screen.getByRole('region', { name: 'Spaces' })
  expect(
    within(spaces)
      .getAllByRole('listitem')
      .map((item) => item.textContent),
  ).toEqual(['Space 2Coming in', 'Space 3Waiting', 'Space 110 pages'])
})

it('says what is left once every page is written', async () => {
  open(backup({ state: 'running', progress: { phase: 'open', place: 's1', done: 30, total: 30 } }))
  expect(await screen.findByText(/All the pages are in\. Now each space/)).toBeVisible()
  expect(screen.queryByText('30 of 30 pages')).not.toBeInTheDocument()
})

it('goes on with an import that stopped, and says what removing it would leave', async () => {
  const user = userEvent.setup()
  open(backup({ state: 'failed', error: 'files_gone', can_resume: true, can_remove: true }))
  expect(await screen.findByRole('alert')).toHaveTextContent(/folder of the attachments/)
  answers['/api/v1/atlassian-imports/run/changed-here'] = () => ({
    page: 12,
    extra_page: 1,
    comment: 0,
    audience: 3,
  })
  await user.click(screen.getByRole('button', { name: 'Remove the import' }))
  expect(
    await screen.findByText(/That stays, with the pages that hold it: Pages \(13\)\./),
  ).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Cancel' }))
  answers['/api/v1/atlassian-imports/run/confirm'] = () => row
  await user.click(screen.getByRole('button', { name: 'Resume' }))
  await waitFor(() => expect(sent.some(({ path }) => path.endsWith('/run/confirm'))).toBe(true))
})

it('starts the report from what was left out, and reads it a page at a time', async () => {
  const user = userEvent.setup()
  const outcome = (id: number, patch: Partial<Outcome> = {}): Outcome => ({
    kind: 'attachment',
    source_id: String(id),
    place: 's1',
    state: 'missing',
    code: 'attachment.missing',
    text: 'The file is not in the backup',
    detail: {},
    page_id: null,
    title: null,
    on_page: null,
    name: null,
    ...patch,
  })
  const here = { id: 'p9', title: 'Launch <b>plan</b> & more' }
  answers['/api/v1/atlassian-imports/run/report/totals'] = () => [
    { kind: 'page', state: 'same', code: null, count: 49_000, text: '' },
    {
      kind: 'attachment',
      state: 'missing',
      code: 'attachment.missing',
      count: 1000,
      text: 'The file is not in the backup',
    },
  ]
  answers['/api/v1/atlassian-imports/run/report'] = (search) =>
    search.get('kind') === 'page'
      ? {
          items: [
            outcome(9, {
              kind: 'page',
              state: 'same',
              code: null,
              text: '',
              page_id: 'p9',
              title: 'Launch plan',
            }),
          ],
          next: null,
        }
      : search.get('after')
        ? { items: [outcome(2), outcome(3, { name: 'plan.pdf', on_page: here })], next: null }
        : { items: [outcome(1)], next: 'cursor' }
  open(backup({ state: 'done', can_remove: true }))
  expect(await screen.findByText(/49,000 of 50,000 things are here the same\./)).toBeVisible()
  expect(await screen.findByText('1 of 1,000')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Show more' }))
  expect(await screen.findByText('3 of 1,000')).toBeVisible()
  // What is on a page is told by it, and what is on a page they may not open by its id alone.
  const file = screen.getByRole('link', { name: 'File on Launch <b>plan</b> & more' })
  expect(file).toHaveAttribute('href', '/pages/p9')
  expect(file.closest('li')).toHaveTextContent('plan.pdf · Space 1 · 3')
  expect(screen.getByText('2').closest('li')).toHaveTextContent('Files · Space 1')
  const asked = sent.filter(({ path }) => path.endsWith('/run/report'))
  expect(asked.map(({ search }) => [search.get('state'), search.get('after')])).toEqual([
    ['missing', null],
    ['missing', 'cursor'],
  ])
  await user.selectOptions(screen.getByRole('combobox', { name: 'How it ended' }), '')
  await user.selectOptions(screen.getByRole('combobox', { name: 'Kind' }), 'page')
  expect(await screen.findByRole('link', { name: 'Launch plan' })).toHaveAttribute(
    'href',
    '/pages/p9',
  )
})

it('calls people and spaces by name, and says where rules are made again', async () => {
  const one = (patch: Partial<Outcome>): Outcome => ({
    kind: 'person',
    source_id: '00f1',
    place: null,
    state: 'same',
    code: null,
    text: '',
    detail: {},
    page_id: null,
    title: null,
    on_page: null,
    name: null,
    ...patch,
  })
  const text = 'Rules of Automation for Jira: they have to be made again here, as automations'
  const rules = { state: 'missing' as const, code: 'automation.rules', text }
  answers['/api/v1/atlassian-imports/run/report/totals'] = () => [
    { kind: 'person', state: 'same', code: null, count: 4, text: '' },
  ]
  answers['/api/v1/atlassian-imports/run/report'] = () => ({
    items: [
      one({ name: 'Ada L' }),
      one({ source_id: '00f2' }),
      one({ kind: 'space', source_id: '1114', place: 's1', name: 'Engineering' }),
      one({ kind: 'automation_rule', source_id: '7', ...rules, detail: { enabled: false } }),
    ],
    next: null,
  })
  open(backup({ state: 'done', can_remove: true }))
  const rows = within((await screen.findByText('Ada L')).closest('ul')!).getAllByRole('listitem')
  expect(rows.map((row) => row.textContent)).toEqual([
    'Ada LPeople · 00f1The same',
    'Someone of the sourcePeople · 00f2The same',
    'EngineeringSpaces · 1114The same',
    `A rule of AutomationRules of Automation for Jira · 7 · turned off thereLeft out: ${text}. Open the automations`,
  ])
  expect(screen.getByRole('link', { name: /^Open the automations/ })).toHaveAttribute(
    'href',
    '/w/lab/automations',
  )
})

it.each([
  ['same', 'Everything is here'],
  ['missing', 'The import is finished'],
] as const)('says everything is here only when nothing was left out: %s', async (state, title) => {
  answers['/api/v1/atlassian-imports/run/report/totals'] = () => [
    { kind: 'page', state: 'same', code: null, count: 4, text: '' },
    { kind: 'page', state, code: null, count: 3, text: '' },
  ]
  answers['/api/v1/atlassian-imports/run/report'] = () => ({ items: [], next: null })
  open(backup({ state: 'done', can_remove: true }))
  expect(await screen.findByRole('heading', { level: 1, name: title })).toBeVisible()
})

it.each([
  ['editor', 'Only the admins of the workspace import from Confluence and Jira'],
  ['admin', 'It does not exist, or you cannot open it'],
] as const)('gives one answer about an import that is not theirs: %s', async (role, title) => {
  delete answers['/api/v1/atlassian-imports/run']
  open(backup(), '', role)
  await waitFor(() => expect(sent.some(({ path }) => path.endsWith('/run'))).toBe(true))
  await act(() => new Promise((done) => setTimeout(done, 20)))
  expect(screen.getByRole('heading', { name: title })).toBeVisible()
})

it('leads back to where documents are imported, in the project one came from', async () => {
  const project = (slug: string, patch = {}) => ({
    id: slug,
    slug,
    name: slug,
    role: 'editor',
    is_default: false,
    ...patch,
  })
  answers['/api/v1/workspaces/w/projects'] = () => [
    project('general', { is_default: true }),
    project('atlas'),
  ]
  open(backup(), '?project=atlas')
  expect(await screen.findByRole('link', { name: 'Import' })).toHaveAttribute(
    'href',
    '/w/lab/p/atlas/import',
  )
})

it('reads the backup again when its dates were taken in another time zone', async () => {
  const user = userEvent.setup()
  open(backup())
  answers['/api/v1/atlassian-imports/run/read-again'] = () => ({ ...row, state: 'analyzing' })
  await user.selectOptions(
    await screen.findByRole('combobox', { name: 'Time zone of the old server' }),
    'Europe/Rome',
  )
  await user.click(screen.getByRole('button', { name: 'Read the backup again' }))
  await waitFor(() =>
    expect(sent.find(({ path }) => path.endsWith('/read-again'))?.body).toEqual({
      timezone: 'Europe/Rome',
      nested_groups: null,
    }),
  )
})

it('matches a group the backup does not explain, and never by its name alone', async () => {
  const user = userEvent.setup()
  answers['/api/v1/workspaces/w/groups'] = () => [
    { id: 'g1', name: 'Staff', people: [{ user_id: 'me' }, { user_id: 'sara' }] },
    { id: 'g2', name: 'Design', people: [] },
  ]
  const group = { name: 'staff', group_id: null, suggested: { id: 'g1', name: 'Staff' } }
  const waiting = backup()
  open({ ...waiting, analysis: { ...waiting.analysis!, groups: [group] } })
  const which = await screen.findByRole('combobox', { name: 'Which group of here staff is' })
  expect(which).toHaveValue('')
  expect(screen.getByText(/choose it only if the people are the same/)).toBeVisible()
  await screen.findByRole('option', { name: 'Staff' })
  row = { ...row, analysis: { ...row.analysis!, groups: [{ ...group, group_id: 'g1' }] } }
  await user.selectOptions(which, 'Staff')
  await waitFor(() => expect(changes()).toEqual([{ groups: { staff: 'g1' } }]))
  expect(await screen.findByText('2 people in it now will read what it read there.')).toBeVisible()
})

it('asks to accept what may open pages to more people, and saves it with the confirmation', async () => {
  const user = userEvent.setup()
  const waiting = backup()
  open({
    ...waiting,
    analysis: {
      ...waiting.analysis!,
      to_accept: ['restriction.unknown_page'],
      losses: [
        {
          code: 'restriction.unknown_page',
          state: 'missing',
          count: 3,
          text: 'Restrictions that do not say which page they are for',
        },
      ],
    },
  })
  const start = await screen.findByRole('button', { name: 'Import 10 pages' })
  expect(start).toBeDisabled()
  await user.click(screen.getByRole('checkbox', { name: /may be read by more people than there/ }))
  // Nothing is said for good before the button.
  expect(changes()).toEqual([])
  await user.click(screen.getByRole('checkbox', { name: /make the document that proves/ }))
  answers['/api/v1/atlassian-imports/run/confirm'] = () => row
  await user.click(start)
  await waitFor(() =>
    expect(
      sent.filter(({ method }) => method !== 'GET').map(({ method, body }) => [method, body]),
    ).toEqual([
      ['PATCH', { parity: false, accept: ['restriction.unknown_page'] }],
      ['POST', null],
    ]),
  )
})

it('asks who could still log in when the backup does not say, and lets nobody in until then', async () => {
  const user = userEvent.setup()
  const nobody = { total: 0, with_account: 0, without_account: 0, below_level: 0, some: 0 }
  const row = (active: boolean) =>
    backup(
      {
        analysis: {
          ...backup().analysis!,
          unsaid_people: { total: 40, with_account: 12, active },
          places: [
            place(1, active ? {} : { untold: true, readers: null }),
            place(2, active ? {} : { readers: nobody }),
          ],
        },
      },
      [],
    )
  open(row(false))
  const asked = await screen.findByRole('checkbox', { name: 'All of them could still log in' })
  expect(asked).not.toBeChecked()
  expect(
    screen.getByText(/names 40 people and does not say.* 12 of them have an acc/),
  ).toBeVisible()
  expect(screen.getByText(/^Until you say so, none of them comes in/)).toBeVisible()
  // What stays out for it, and what comes in for nobody, are said before confirming.
  expect(screen.getByText(/stay out: the backup does not say who could still read/)).toBeVisible()
  expect(screen.getByText(/^1 of the spaces you chose comes in with nobody here/)).toBeVisible()
  expect(screen.getByRole('button', { name: 'Import 10 pages' })).toBeEnabled()

  answers['/api/v1/atlassian-imports/run'] = () => row(true)
  await user.click(asked)
  expect(changes()).toEqual([{ people_active: true }])
  await waitFor(() => expect(asked).toBeChecked())
  expect(await screen.findByRole('button', { name: 'Import 20 pages' })).toBeEnabled()
  expect(screen.queryByText(/comes in with nobody here/)).toBeNull()
  // It may be taken back until the import is confirmed.
  await user.click(asked)
  expect(changes().at(-1)).toEqual({ people_active: false })
})

it('says that a project already here keeps the people it has', async () => {
  const earlier = { project_id: 'p', name: 'Handbook', trashed: false }
  open(backup({}, [place(1, { earlier, everyone: true, readers_if_open: 9 })]))
  expect(await screen.findByText(/goes on in Handbook, for the people it has now/)).toBeVisible()
  expect(screen.queryByText(/will read it/)).not.toBeInTheDocument()
  expect(screen.queryByRole('combobox', { name: 'Who reads Space 1' })).not.toBeInTheDocument()
})

it('downloads the document of parity, or makes it again after it failed', async () => {
  const user = userEvent.setup()
  answers['/api/v1/atlassian-imports/run/report/totals'] = () => []
  answers['/api/v1/atlassian-imports/run/report'] = () => ({ items: [], next: null })
  open(backup({ state: 'done', parity: 'failed' }))
  answers['/api/v1/atlassian-imports/run/parity'] = () => {
    row = { ...row, parity: 'ready' }
    return row
  }
  await user.click(await screen.findByRole('button', { name: 'Make it again' }))
  expect(await screen.findByRole('link', { name: 'Download the document' })).toHaveAttribute(
    'href',
    '/api/v1/atlassian-imports/run/parity',
  )
})
