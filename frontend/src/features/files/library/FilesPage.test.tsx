import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { UploadsProvider } from '@/features/files/UploadsProvider'
import { ProjectScopeContext } from '@/features/projects/scope'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import type { FileBatch, FilesSummary, ProjectFile } from './api'
import { FilesPage } from './FilesPage'

const workspace = {
  id: 'w1',
  slug: 'acme',
  name: 'Acme',
  kind: 'company',
  role: 'editor',
  clearance_rank: 30,
} as Workspace

const project = {
  id: 'p1',
  workspace_id: 'w1',
  slug: 'orders',
  name: 'Orders portal',
  default_level_rank: 10,
  role: 'editor',
} as Project

const qa = { id: 'page-qa', title: 'QA release 2.4' }
const sara = {
  key: 'u:00000000-0000-0000-0000-000000000001',
  kind: 'person' as const,
  user_id: '00000000-0000-0000-0000-000000000001',
  name: 'Sara Bianchi',
  client_name: null,
  owner_name: null,
}
const claude = {
  key: 't:00000000-0000-0000-0000-000000000002',
  kind: 'agent' as const,
  user_id: sara.user_id,
  name: 'Claude Code',
  client_name: 'Claude Code',
  owner_name: 'Sara Bianchi',
}

function shot(id: string, change: Partial<ProjectFile> = {}): ProjectFile {
  return {
    id,
    kind: 'upload',
    origin: 'upload',
    item_id: id,
    attachment_id: `att-${id}`,
    name: `${id}.zip`,
    content_type: 'application/zip',
    file_type: null,
    type_group: 'archive',
    size_bytes: 120_000,
    level_rank: 10,
    created_at: '2026-11-26T09:00:00Z',
    uploader: sara,
    batch_id: 'b-first',
    used_in: { count: 1, first: qa },
    copy_of: null,
    twins: 2,
    old: false,
    large: false,
    trash_with_page: false,
    trashed_at: null,
    purge_at: null,
    extraction: null,
    ...change,
  }
}

const originals = Array.from({ length: 9 }, (_, index) => shot(`fix-0${index + 1}`))
const copies = originals.map((file) =>
  shot(`${file.id}-again`, {
    name: file.name,
    batch_id: 'b-again',
    uploader: claude,
    created_at: '2026-11-26T11:00:00Z',
    used_in: { count: 0, first: null },
    copy_of: { id: file.id, name: file.name },
  }),
)

const batches: FileBatch[] = [
  {
    id: 'b-again',
    uploader: claude,
    started_at: '2026-11-26T11:00:00Z',
    file_count: 9,
    total_bytes: 9 * 120_000,
    used_count: 0,
    used_summary_page: null,
    duplicate_of: { id: 'b-first', started_at: '2026-11-26T09:00:00Z', page: qa },
    files: copies,
    more: false,
  },
  {
    id: 'b-first',
    uploader: sara,
    started_at: '2026-11-26T09:00:00Z',
    file_count: 9,
    total_bytes: 9 * 120_000,
    used_count: 9,
    used_summary_page: qa,
    duplicate_of: null,
    files: originals,
    more: false,
  },
]

// An upload larger than the 24 files a batch comes with.
const big = Array.from({ length: 25 }, (_, index) =>
  shot(`big-${String(index + 1).padStart(2, '0')}`, {
    batch_id: 'b-big',
    created_at: '2026-11-26T12:00:00Z',
    used_in: { count: 0, first: null },
    twins: 1,
  }),
)
const bigBatch: FileBatch = {
  id: 'b-big',
  uploader: sara,
  started_at: '2026-11-26T12:00:00Z',
  file_count: big.length,
  total_bytes: big.length * 120_000,
  used_count: 0,
  used_summary_page: null,
  duplicate_of: null,
  files: big.slice(0, 24),
  more: true,
}

const summary: FilesSummary = {
  total: { count: 18, bytes: 18 * 120_000 },
  recent_7d: { count: 18, by_agents: 9 },
  used: { count: 9, bytes: 9 * 120_000 },
  unused: { count: 0, bytes: 0 },
  copies: { count: 9, bytes: 9 * 120_000 },
  old: { count: 0, bytes: 0 },
  large: { count: 0, bytes: 0 },
  types: [{ type_group: 'archive', count: 18 }],
  origins: [{ origin: 'upload', count: 18 }],
  uploaders: [
    { key: sara.key, kind: 'person', name: sara.name, owner_name: null, count: 9 },
    { key: claude.key, kind: 'agent', name: claude.name, owner_name: sara.name, count: 9 },
  ],
}

const posted: { path: string; body: unknown }[] = []

function stubApi({
  empty = false,
  large,
  many = 0,
  failRestores = 0,
}: {
  empty?: boolean
  /** An upload of 25 files: the newest one, open, or the oldest, closed and never listed. */
  large?: 'newest' | 'oldest'
  many?: number
  /** How many restores fail before they work. */
  failRestores?: number
} = {}) {
  let failing = failRestores
  const requests: URL[] = []
  posted.length = 0
  vi.stubGlobal('fetch', async (input: Request) => {
    const url = new URL(input.url)
    requests.push(url)
    const base = '/api/v1/projects/p1/files'
    if (input.method === 'PUT' && url.pathname.endsWith('/level')) {
      posted.push({ path: url.pathname, body: await input.json() })
      return new Response(null, { status: 204 })
    }
    if (input.method === 'POST') {
      const body = (await input.json()) as { ids?: string[]; page_id?: string }
      posted.push({ path: url.pathname, body })
      if (url.pathname.endsWith('/restore') && failing > 0) {
        failing -= 1
        return Response.json({ code: 'unavailable', message: 'Try later' }, { status: 503 })
      }
      if (url.pathname.endsWith('/insert')) {
        return Response.json({ page_id: body.page_id, block_id: 'block-1', version: 4 })
      }
      return Response.json({ ids: body.ids })
    }
    if (url.pathname === '/api/v1/search/suggest') {
      const q = url.searchParams.get('q') ?? ''
      const items = [
        { page_id: 'page-checkout', title: 'Checkout redesign' },
        { page_id: qa.id, title: qa.title },
      ]
        .filter((item) => item.title.toLowerCase().startsWith(q.toLowerCase()))
        .map((item) => ({
          ...item,
          item_id: `item-${item.page_id}`,
          kind: 'page',
          project_id: 'p1',
          icon: null,
          level_rank: 10,
        }))
      return Response.json({ items })
    }
    if (url.pathname === '/api/v1/auth/me') {
      return Response.json({ user: { id: sara.user_id, name: sara.name }, workspaces: [workspace] })
    }
    if (url.pathname === '/api/v1/workspaces/w1/projects') {
      // The workspace's default project comes first: uploads from this tab never go there.
      return Response.json([
        { ...project, id: 'p-general', slug: 'general', name: 'General', is_default: true },
        project,
      ])
    }
    if (url.pathname === '/api/v1/workspaces/w1/levels') {
      return Response.json([
        { rank: 0, name: 'Public', color: null },
        { rank: 10, name: 'Internal', color: null },
        { rank: 20, name: 'Restricted', color: null },
        { rank: 30, name: 'Confidential', color: null },
      ])
    }
    if (url.pathname === '/api/v1/projects/p1/pages') {
      return Response.json([
        {
          node: 'page',
          id: qa.id,
          title: qa.title,
          icon: null,
          kind: 'doc',
          level_rank: 0,
          parent_id: null,
          private: false,
          project_id: 'p1',
          has_children: false,
          updated_at: '2026-11-26T09:00:00Z',
        },
        {
          node: 'page',
          id: 'page-db',
          title: 'Orders board',
          icon: null,
          kind: 'database',
          level_rank: 10,
          parent_id: null,
          private: false,
          project_id: 'p1',
          has_children: false,
          updated_at: '2026-11-26T09:00:00Z',
        },
      ])
    }
    if (url.pathname === `${base}/summary`) {
      return Response.json(
        empty
          ? {
              ...summary,
              total: { count: 0, bytes: 0 },
              used: { count: 0, bytes: 0 },
              copies: { count: 0, bytes: 0 },
            }
          : summary,
      )
    }
    if (url.pathname === `${base}/batches`) {
      const lens = url.searchParams.get('lens')
      const oldest = { ...bigBatch, started_at: '2026-11-25T08:00:00Z' }
      const all =
        large === 'newest'
          ? [bigBatch, ...batches]
          : large === 'oldest'
            ? [...batches, oldest]
            : batches
      const shown = empty ? [] : lens === 'copies' ? batches.slice(0, 1) : all
      return Response.json({ batches: shown, next_cursor: null })
    }
    if (url.pathname === base && url.searchParams.get('batch_id') === bigBatch.id) {
      // Two pages: the list of a batch follows its cursor to the end.
      return Response.json(
        url.searchParams.get('cursor')
          ? { files: big.slice(20), next_cursor: null }
          : { files: big.slice(0, 20), next_cursor: 'more' },
      )
    }
    if (url.pathname === base && many) {
      // Page after page, as the table asks for them.
      const from = Number(url.searchParams.get('cursor') ?? 0)
      const to = from + Number(url.searchParams.get('limit') ?? 50)
      const files = Array.from({ length: Math.min(to, many) - from }, (_, index) =>
        shot(`many-${from + index}`, { used_in: { count: 0, first: null }, twins: 1 }),
      )
      return Response.json({ files, next_cursor: to < many ? String(to) : null })
    }
    if (url.pathname === base) {
      const q = url.searchParams.get('q') ?? ''
      const all = [...copies, ...originals].filter((file) => file.name.includes(q))
      return Response.json({ files: all, next_cursor: null })
    }
    if (url.pathname.startsWith(`${base}/`)) {
      const id = url.pathname.slice(base.length + 1)
      const file = [...copies, ...originals].find((item) => item.id === id)
      if (file) {
        return Response.json({
          ...file,
          pages: file.used_in.count
            ? [
                {
                  id: qa.id,
                  title: qa.title,
                  icon: null,
                  level_rank: 10,
                  updated_at: file.created_at,
                },
              ]
            : [],
          page_count: file.used_in.count,
        })
      }
    }
    return Response.json({ code: 'not_found', message: 'Not found' }, { status: 404 })
  })
  return requests
}

function showFiles(path = '/w/acme/p/orders/files', scope: Project = project) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <UploadsProvider>
          <Toaster>
            <ShellPageContext.Provider
              value={{
                workspace,
                setTitle: () => {},
                topBarSlots: { level: null, presence: null, actions: null },
              }}
            >
              <ProjectScopeContext.Provider value={scope}>
                <MemoryRouter initialEntries={[path]}>
                  <Routes>
                    <Route path="/w/:workspace/p/:project/files/:fileId?" element={<FilesPage />} />
                  </Routes>
                </MemoryRouter>
              </ProjectScopeContext.Provider>
            </ShellPageContext.Provider>
          </Toaster>
        </UploadsProvider>
      </TooltipProvider>
    </QueryClientProvider>,
  )
}

afterEach(async () => {
  cleanup()
  vi.unstubAllGlobals()
  await i18n.changeLanguage('en')
})

describe('the files ledger', () => {
  it('shows the health of the project and the uploads, with the duplicate one flagged', async () => {
    stubApi()
    showFiles()

    expect(await screen.findByText('18 files')).toBeVisible()
    expect(screen.getByText(/9 from agents/)).toBeVisible()
    const lenses = screen.getByRole('group', { name: 'Lenses' })
    expect(within(lenses).getByRole('button', { name: /9 identical copies/ })).toHaveAttribute(
      'aria-pressed',
      'false',
    )

    const ledger = await screen.findByRole('tree', { name: 'Uploads' })
    expect(within(ledger).getByText('Duplicate upload.')).toBeVisible()
    expect(
      within(ledger).getByText(
        /The same 9 files were already uploaded at .* and are in «QA release 2.4»/,
      ),
    ).toBeVisible()
    // The newest batch and the duplicate one are open on their files.
    expect(within(ledger).getAllByText('Copy of fix-01.zip')[0]).toBeVisible()
    expect(within(ledger).getByText(/agent of Sara Bianchi/)).toBeVisible()
  })

  it('narrows the ledger with a lens of the strip and says what it keeps', async () => {
    const requests = stubApi()
    showFiles()

    fireEvent.click(await screen.findByRole('button', { name: /9 identical copies/ }))

    expect(await screen.findByText('9 identical copies,')).toBeVisible()
    expect(screen.getByRole('button', { name: /9 identical copies/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(
      requests.some(
        (url) => url.pathname.endsWith('/batches') && url.searchParams.get('lens') === 'copies',
      ),
    ).toBe(true)

    fireEvent.click(screen.getByRole('button', { name: 'Clear the lens' }))
    expect(screen.getByRole('button', { name: /9 identical copies/ })).toHaveAttribute(
      'aria-pressed',
      'false',
    )
  })

  it('opens a file in place with where it is used', async () => {
    stubApi()
    showFiles()

    const ledger = await screen.findByRole('tree', { name: 'Uploads' })
    // The first upload opens on its originals, the ones its page shows.
    await within(ledger).findAllByText('Copy of fix-01.zip')
    fireEvent.click(ledger.querySelector('[data-nav="b:b-first"]')!)
    fireEvent.click(within(ledger).getAllByText('fix-01.zip').at(-1)!)
    const peek = await screen.findByRole('region', { name: 'Details of fix-01.zip' })
    expect(within(peek).getByRole('button', { name: /Copy link/ })).toBeVisible()
    expect(within(peek).getByText('Used in')).toBeVisible()
    expect(await within(peek).findByRole('link', { name: 'QA release 2.4' })).toHaveAttribute(
      'href',
      '/w/acme/p/orders/pages/page-qa',
    )
  })

  it('uploads from the tab into its own project only', async () => {
    stubApi()
    showFiles()

    fireEvent.click(await screen.findByRole('button', { name: 'Upload' }))
    const dialog = await screen.findByRole('dialog', { name: 'Upload files' })
    const where = within(dialog).getByRole('combobox', { name: 'Project' })
    await vi.waitFor(() => expect(where).toHaveValue('p1'))
    expect(where).toBeDisabled()
    expect(
      within(where)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['Orders portal'])
  })

  it('explains where files come from in an empty project', async () => {
    stubApi({ empty: true })
    showFiles()

    expect(await screen.findByText('No files in Orders portal yet')).toBeVisible()
    expect(screen.getByText('From an agent')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Upload files' })).toBeVisible()

    // With the last file trashed, the way to the trash stays.
    fireEvent.click(screen.getByRole('button', { name: 'Trash' }))
    expect(await screen.findByText('The trash is empty')).toBeVisible()
  })

  it('lists every file in a table with a preview of the chosen one', async () => {
    stubApi()
    showFiles()

    fireEvent.click(await screen.findByRole('radio', { name: 'All files' }))
    const table = await screen.findByRole('grid', { name: 'Files of the project' })
    expect(within(table).getByRole('columnheader', { name: 'Date' })).toHaveAttribute(
      'aria-sort',
      'descending',
    )
    const panel = screen.getByRole('complementary', { name: 'Preview' })
    // The first row is chosen at first: a copy, with a way to its original.
    expect(await within(panel).findByText('Identical copy')).toBeVisible()
    fireEvent.click(within(panel).getByRole('button', { name: 'Show the original' }))
    // The original itself opens, with the page that keeps it.
    const look = await screen.findByRole('dialog', { name: 'Quick Look: fix-01.zip' })
    expect(await within(look).findByRole('link', { name: 'QA release 2.4' })).toBeVisible()
    expect(within(look).queryByText('Identical copy')).toBeNull()
  })

  it('searches by name in the table', async () => {
    const requests = stubApi()
    showFiles('/w/acme/p/orders/files?q=fix-03')

    expect(await screen.findByRole('grid', { name: 'Files of the project' })).toBeVisible()
    const panel = screen.getByRole('complementary', { name: 'Preview' })
    expect(await within(panel).findByRole('heading', { name: 'fix-03.zip' })).toBeVisible()
    expect(
      requests.some(
        (url) => url.pathname.endsWith('/files') && url.searchParams.get('q') === 'fix-03',
      ),
    ).toBe(true)
  })

  it('walks the ledger with the keyboard and opens Quick Look on Space', async () => {
    stubApi()
    showFiles()
    const ledger = await screen.findByRole('tree', { name: 'Uploads' })
    await within(ledger).findAllByText('Copy of fix-01.zip')

    fireEvent.keyDown(document.body, { key: 'j' })
    expect(ledger.querySelector('[data-focused]')).toHaveAttribute('aria-level', '1')
    // → on an open batch steps onto its first file; → again opens its peek.
    fireEvent.keyDown(document.body, { key: 'ArrowRight' })
    fireEvent.keyDown(document.body, { key: 'ArrowRight' })
    expect(await screen.findByRole('region', { name: 'Details of fix-01.zip' })).toBeVisible()
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(screen.queryByRole('region', { name: 'Details of fix-01.zip' })).toBeNull()

    fireEvent.keyDown(document.body, { key: ' ' })
    const look = await screen.findByRole('dialog', { name: 'Quick Look: fix-01.zip' })
    expect(within(look).getByText('1 of 9')).toBeVisible()
    fireEvent.keyDown(look, { key: 'ArrowRight' })
    expect(await screen.findByRole('dialog', { name: 'Quick Look: fix-02.zip' })).toBeVisible()
  })

  it('walks every file of a large upload once its own list has loaded', async () => {
    stubApi({ large: 'newest' })
    showFiles()
    const ledger = await screen.findByRole('tree', { name: 'Uploads' })
    expect(await within(ledger).findByText('big-25.zip')).toBeVisible()

    // The upload, then its 25 files: the last one is reached, and Quick Look walks it too.
    for (let step = 0; step < 26; step += 1) fireEvent.keyDown(document.body, { key: 'j' })
    fireEvent.keyDown(document.body, { key: ' ' })
    const look = await screen.findByRole('dialog', { name: 'Quick Look: big-25.zip' })
    expect(within(look).getByText('25 of 34')).toBeVisible()
  })

  it('lets go of a focused file that the filters now hide', async () => {
    stubApi()
    showFiles()
    const ledger = await screen.findByRole('tree', { name: 'Uploads' })
    await within(ledger).findAllByText('Copy of fix-01.zip')

    // The keyboard reaches the first upload's first file: an original, shown in a page.
    for (let step = 0; step < 11; step += 1) fireEvent.keyDown(document.body, { key: 'j' })
    fireEvent.keyDown(document.body, { key: 'ArrowRight' })
    fireEvent.keyDown(document.body, { key: 'ArrowRight' })
    expect(ledger.querySelector('[data-focused]')).toHaveAttribute('data-file', 'fix-01')

    // The copies lens hides it: Delete has nothing to act on.
    fireEvent.click(screen.getByRole('button', { name: /9 identical copies/ }))
    expect(await screen.findByText('9 identical copies,')).toBeVisible()
    expect(ledger.querySelector('[data-focused]')).toBeNull()
    fireEvent.keyDown(document.body, { key: 'Delete' })
    expect(screen.queryByRole('dialog', { name: /to the trash\?/ })).toBeNull()
    expect(posted).toEqual([])
  })

  it('chooses every file listed, also in closed uploads, and trashes a whole closed upload', async () => {
    const requests = stubApi({ large: 'oldest' })
    showFiles()
    const ledger = await screen.findByRole('tree', { name: 'Uploads' })
    await within(ledger).findAllByText('Copy of fix-01.zip')

    // The copies, the originals and the 25 files of the oldest upload, none of them open.
    fireEvent.keyDown(document.body, { key: 'a', metaKey: true })
    const bar = await screen.findByRole('toolbar', { name: 'Actions on the chosen files' })
    expect(await within(bar).findByText('43 files chosen')).toBeVisible()
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(screen.queryByRole('toolbar', { name: 'Actions on the chosen files' })).toBeNull()

    // On the closed upload, Delete moves all 25 of its files, not the 24 it came with.
    for (let step = 0; step < 12; step += 1) fireEvent.keyDown(document.body, { key: 'j' })
    expect(ledger.querySelector('[data-focused]')).toHaveAttribute('data-nav', 'b:b-big')
    fireEvent.keyDown(document.body, { key: 'Delete' })
    await vi.waitFor(() => expect(posted).toHaveLength(1))
    expect(posted[0]).toEqual({
      path: '/api/v1/projects/p1/files/trash',
      body: { ids: big.map((file) => file.id) },
    })
    expect(requests.some((url) => url.searchParams.get('batch_id') === 'b-big')).toBe(true)
  })

  it('goes from the search to the files with ↓, and keeps file keys off other controls', async () => {
    stubApi()
    showFiles()
    const ledger = await screen.findByRole('tree', { name: 'Uploads' })
    await within(ledger).findAllByText('Copy of fix-01.zip')

    // A key pressed on a button of the bar is that button's, not the files'.
    const upload = screen.getByRole('button', { name: 'Upload' })
    upload.focus()
    fireEvent.keyDown(upload, { key: 'j' })
    fireEvent.keyDown(upload, { key: 'x' })
    expect(ledger.querySelector('[data-focused]')).toBeNull()
    expect(screen.queryByRole('toolbar', { name: 'Actions on the chosen files' })).toBeNull()

    const search = screen.getByRole('searchbox', { name: 'Search by name' })
    search.focus()
    fireEvent.keyDown(search, { key: 'ArrowDown' })
    expect(ledger).toHaveFocus()
    expect(ledger.querySelector('[data-focused]')).toHaveAttribute('data-nav', 'b:b-again')
    fireEvent.keyDown(ledger, { key: 'j' })
    expect(ledger.querySelector('[data-focused]')).toHaveAttribute('data-file', 'fix-01-again')
  })

  it('gives the keyboard back to the list when Quick Look and the insert picker close', async () => {
    stubApi()
    showFiles()
    const ledger = await screen.findByRole('tree', { name: 'Uploads' })
    await within(ledger).findAllByText('Copy of fix-01.zip')
    ledger.focus()
    fireEvent.keyDown(ledger, { key: 'j' })
    fireEvent.keyDown(ledger, { key: 'j' })

    fireEvent.keyDown(ledger, { key: ' ' })
    const look = await screen.findByRole('dialog', { name: 'Quick Look: fix-01.zip' })
    fireEvent.keyDown(look, { key: 'Escape' })
    await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    await vi.waitFor(() => expect(ledger).toHaveFocus())

    fireEvent.keyDown(ledger, { key: 'i' })
    const picker = await screen.findByRole('dialog', { name: 'Insert «fix-01.zip» into a page' })
    fireEvent.keyDown(within(picker).getByRole('combobox'), { key: 'Escape' })
    await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    await vi.waitFor(() => expect(ledger).toHaveFocus())
  })

  it('opens a file from its own address', async () => {
    stubApi()
    showFiles('/w/acme/p/orders/files/fix-05')

    const look = await screen.findByRole('dialog', { name: 'Quick Look: fix-05.zip' })
    expect(within(look).getByRole('heading', { name: 'fix-05.zip' })).toBeVisible()
    expect(await within(look).findByRole('link', { name: 'QA release 2.4' })).toHaveAttribute(
      'href',
      '/w/acme/p/orders/pages/page-qa',
    )
  })

  it('moves a duplicate upload to the trash in one go, with a way back', async () => {
    stubApi()
    showFiles()

    fireEvent.click(await screen.findByRole('button', { name: 'Move the 9 to the trash' }))
    // Copies in no page go without asking.
    await vi.waitFor(() => expect(posted).toHaveLength(1))
    expect(posted[0]).toEqual({
      path: '/api/v1/projects/p1/files/trash',
      body: { ids: copies.map((file) => file.id) },
    })
    expect(await screen.findByText('9 files moved to the trash')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
    await vi.waitFor(() => expect(posted).toHaveLength(2))
    expect(posted[1]).toEqual({
      path: '/api/v1/projects/p1/files/restore',
      body: { ids: copies.map((file) => file.id) },
    })
    expect(await screen.findByText('The 9 files are back where they were')).toBeVisible()
  })

  it('keeps Undo until it works', async () => {
    stubApi({ failRestores: 1 })
    showFiles()

    fireEvent.click(await screen.findByRole('button', { name: 'Move the 9 to the trash' }))
    expect(await screen.findByText('9 files moved to the trash')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(await screen.findByText("The files couldn't be brought back")).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('The 9 files are back where they were')).toBeVisible()
    const ids = copies.map((file) => file.id)
    expect(posted.map(({ path, body }) => [path.split('/').at(-1), body])).toEqual([
      ['trash', { ids }],
      ['restore', { ids }],
      ['restore', { ids }],
    ])
  })

  it('leaves out of Undo a file restored by hand', async () => {
    stubApi()
    showFiles()

    fireEvent.click(await screen.findByRole('button', { name: 'Move the 9 to the trash' }))
    expect(await screen.findByText('9 files moved to the trash')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Trash' }))
    const ledger = await screen.findByRole('tree', { name: 'Uploads' })
    await vi.waitFor(() => expect(ledger.closest('[aria-busy]')).toBeNull())
    fireEvent.click(within(ledger).getAllByRole('button', { name: 'Restore' })[0]!)

    // Undo now asks only for the other 8: the server takes all or none.
    expect(await screen.findByText('8 files moved to the trash')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
    await vi.waitFor(() => expect(posted).toHaveLength(3))
    expect(posted[1]!.body).toEqual({ ids: [copies[0]!.id] })
    expect(posted[2]!.body).toEqual({ ids: copies.slice(1).map((file) => file.id) })
  })

  it('chooses files with the keyboard and asks before trashing files shown in pages', async () => {
    stubApi()
    showFiles('/w/acme/p/orders/files?view=all&sort=name&order=asc')
    await screen.findByRole('grid', { name: 'Files of the project' })

    fireEvent.keyDown(document.body, { key: 'a', metaKey: true })
    const bar = await screen.findByRole('toolbar', { name: 'Actions on the chosen files' })
    expect(within(bar).getByText('18 files chosen')).toBeVisible()
    fireEvent.keyDown(document.body, { key: 'Backspace' })

    const confirm = await screen.findByRole('dialog', { name: 'Move 18 files to the trash?' })
    expect(within(confirm).getByText(/9 of them show in pages/)).toBeVisible()
    fireEvent.click(within(confirm).getByRole('button', { name: 'Move to trash' }))
    await vi.waitFor(() => expect(posted).toHaveLength(1))
    expect((posted[0]!.body as { ids: string[] }).ids).toHaveLength(18)

    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(screen.queryByRole('toolbar', { name: 'Actions on the chosen files' })).toBeNull()
  })

  it('links to a file in the trash there, and serves none of its bytes', async () => {
    stubApi()
    const writeText = vi.fn(async () => {})
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    const trashed = originals[4]!
    trashed.trashed_at = '2026-11-26T12:00:00Z'
    try {
      showFiles(`/w/acme/p/orders/files/${trashed.id}?state=trash`)
      const look = await screen.findByRole('dialog', { name: `Quick Look: ${trashed.name}` })
      expect(within(look).queryByRole('button', { name: /Download/ })).toBeNull()
      fireEvent.click(within(look).getByRole('button', { name: /Copy link/ }))
      await vi.waitFor(() =>
        expect(writeText).toHaveBeenCalledWith(
          `${window.location.origin}/w/acme/p/orders/files/${trashed.id}?state=trash`,
        ),
      )
    } finally {
      trashed.trashed_at = null
    }
  })

  it('says when a linked file cannot be opened, with a way back', async () => {
    stubApi()
    showFiles('/w/acme/p/orders/files/gone-for-good')

    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText("This file can't be opened")).toBeVisible()
    fireEvent.click(within(alert).getByRole('button', { name: 'Back to the files' }))
    await vi.waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  })

  it('moves more than 200 files to the trash in turns the server takes', async () => {
    const requests = stubApi({ many: 205 })
    showFiles('/w/acme/p/orders/files?view=all')
    await screen.findByRole('grid', { name: 'Files of the project' })
    expect(await screen.findByText(/The first 100 files/)).toBeVisible()

    fireEvent.keyDown(document.body, { key: 'a', metaKey: true })
    const bar = await screen.findByRole('toolbar', { name: 'Actions on the chosen files' })
    expect(within(bar).getByText('205 files chosen')).toBeVisible()
    fireEvent.keyDown(document.body, { key: 'Backspace' })

    expect(await screen.findByText('205 files moved to the trash')).toBeVisible()
    expect(posted.map(({ body }) => (body as { ids: string[] }).ids.length)).toEqual([200, 5])
    // Choosing every file listed went past the pages loaded so far.
    expect(
      requests
        .filter((url) => url.pathname.endsWith('/files'))
        .map((url) => url.searchParams.get('cursor')),
    ).toEqual(expect.arrayContaining([null, '100', '200']))
  })

  it('inserts a file at the end of a page picked by its title', async () => {
    stubApi()
    showFiles('/w/acme/p/orders/files/fix-05-again')

    const look = await screen.findByRole('dialog', { name: 'Quick Look: fix-05.zip' })
    fireEvent.click(within(look).getByRole('button', { name: /Insert into page/ }))
    const picker = await screen.findByRole('dialog', { name: 'Insert «fix-05.zip» into a page' })
    // Doc pages only: a database cannot take a file block.
    const option = await within(picker).findByRole('option', { name: /QA release 2.4/ })
    expect(within(picker).queryByRole('option', { name: /Orders board/ })).toBeNull()
    // The page is read more widely than the file: said before anything happens.
    expect(within(picker).getByText(/its readers won’t see this file/)).toBeVisible()

    fireEvent.click(option)
    await vi.waitFor(() =>
      expect(posted).toContainEqual({
        path: '/api/v1/projects/p1/files/fix-05-again/insert',
        body: { page_id: 'page-qa' },
      }),
    )
    expect(await screen.findByText('Inserted into «QA release 2.4»')).toBeVisible()
  })

  it('says a file was inserted even when the list of pages closed meanwhile', async () => {
    stubApi()
    showFiles('/w/acme/p/orders/files/fix-05-again')

    const look = await screen.findByRole('dialog', { name: 'Quick Look: fix-05.zip' })
    fireEvent.click(within(look).getByRole('button', { name: /Insert into page/ }))
    const picker = await screen.findByRole('dialog', { name: 'Insert «fix-05.zip» into a page' })
    fireEvent.click(await within(picker).findByRole('option', { name: /QA release 2.4/ }))
    fireEvent.keyDown(picker, { key: 'Escape' })
    expect(screen.queryByRole('dialog', { name: /into a page$/ })).toBeNull()

    expect(await screen.findByText('Inserted into «QA release 2.4»')).toBeVisible()
  })

  it('looks for the page to insert into among the pages of the project only', async () => {
    const requests = stubApi()
    showFiles('/w/acme/p/orders/files/fix-05-again')

    const look = await screen.findByRole('dialog', { name: 'Quick Look: fix-05.zip' })
    fireEvent.click(within(look).getByRole('button', { name: /Insert into page/ }))
    const picker = await screen.findByRole('dialog', { name: 'Insert «fix-05.zip» into a page' })
    fireEvent.change(within(picker).getByRole('combobox'), { target: { value: 'Check' } })

    expect(await within(picker).findByRole('option', { name: /Checkout redesign/ })).toBeVisible()
    const asked = requests.find((url) => url.pathname === '/api/v1/search/suggest')
    expect(asked?.searchParams.getAll('project_id')).toEqual(['p1'])
  })

  it('inserts on Enter only once the pages found match what was typed', async () => {
    stubApi()
    showFiles('/w/acme/p/orders/files/fix-05-again')

    const look = await screen.findByRole('dialog', { name: 'Quick Look: fix-05.zip' })
    fireEvent.click(within(look).getByRole('button', { name: /Insert into page/ }))
    const picker = await screen.findByRole('dialog', { name: 'Insert «fix-05.zip» into a page' })
    await within(picker).findByRole('option', { name: /QA release 2.4/ })
    const field = within(picker).getByRole('combobox')
    // Typed and sent at once: the root page still listed is not what was asked for.
    fireEvent.change(field, { target: { value: 'Check' } })
    fireEvent.keyDown(field, { key: 'Enter' })
    // Nor is anything picked while an input method is composing.
    await within(picker).findByRole('option', { name: /Checkout redesign/ })
    fireEvent.keyDown(field, { key: 'Enter', isComposing: true })
    expect(posted).toEqual([])

    fireEvent.keyDown(field, { key: 'Enter' })
    await vi.waitFor(() =>
      expect(posted).toEqual([
        {
          path: '/api/v1/projects/p1/files/fix-05-again/insert',
          body: { page_id: 'page-checkout' },
        },
      ]),
    )
  })

  it('offers higher levels for a standalone page attachment', async () => {
    stubApi()
    const file = originals[0]!
    const original = { ...file }
    Object.assign(file, { kind: 'page', origin: 'page', item_id: null, attachment_id: file.id })
    try {
      showFiles(`/w/acme/p/orders/files/${file.id}`)
      const look = await screen.findByRole('dialog', { name: `Quick Look: ${file.name}` })
      const select = await within(look).findByRole('combobox', { name: 'Raise file level' })
      expect(
        within(select)
          .getAllByRole('option')
          .map((option) => option.getAttribute('value')),
      ).toEqual(['', '20', '30'])
      fireEvent.change(select, { target: { value: '20' } })
      await vi.waitFor(() =>
        expect(posted).toEqual([
          { path: `/api/v1/projects/p1/files/${file.id}/level`, body: { level_rank: 20 } },
        ]),
      )
    } finally {
      Object.assign(file, original)
    }
  })

  it('leaves imported files to their page', async () => {
    stubApi()
    const imported = originals[0]!
    imported.origin = 'import'
    imported.trash_with_page = true
    try {
      showFiles(`/w/acme/p/orders/files/${imported.id}`)
      const look = await screen.findByRole('dialog', { name: `Quick Look: ${imported.name}` })
      expect(within(look).getByText('Goes to the trash with its page.')).toBeVisible()
      expect(within(look).queryByRole('button', { name: /Move to trash/ })).toBeNull()
    } finally {
      imported.origin = 'upload'
      imported.trash_with_page = false
    }
  })

  it('tells readers too why an imported file has no trash', async () => {
    stubApi()
    const imported = originals[0]!
    imported.origin = 'import'
    imported.trash_with_page = true
    try {
      showFiles(`/w/acme/p/orders/files/${imported.id}`, { ...project, role: 'viewer' })
      const look = await screen.findByRole('dialog', { name: `Quick Look: ${imported.name}` })
      expect(within(look).getByText('Goes to the trash with its page.')).toBeVisible()
    } finally {
      imported.origin = 'upload'
      imported.trash_with_page = false
    }
  })

  it('offers no trash for a choice of imported files only, and counts only what moves', async () => {
    stubApi()
    const imported = [copies[0]!, copies[1]!, originals[0]!, originals[1]!]
    for (const file of imported) {
      file.origin = 'import'
      file.trash_with_page = true
    }
    try {
      showFiles()
      const ledger = await screen.findByRole('tree', { name: 'Uploads' })
      for (const file of imported.slice(0, 2)) {
        fireEvent.click(within(ledger).getByText(file.name), { metaKey: true })
      }
      const bar = await screen.findByRole('toolbar', { name: 'Actions on the chosen files' })
      expect(within(bar).getByText('2 files chosen')).toBeVisible()
      expect(within(bar).getByText('Goes to the trash with its page.')).toBeVisible()
      expect(within(bar).queryByRole('button', { name: /Move to trash/ })).toBeNull()
      cleanup()

      // Every file chosen: the question counts the 14 that go, 7 of them in pages.
      showFiles('/w/acme/p/orders/files?view=all&sort=name&order=asc')
      await screen.findByRole('grid', { name: 'Files of the project' })
      fireEvent.keyDown(document.body, { key: 'a', metaKey: true })
      expect(await screen.findAllByText('18 files chosen')).not.toHaveLength(0)
      fireEvent.keyDown(document.body, { key: 'Backspace' })
      const confirm = await screen.findByRole('dialog', { name: 'Move 14 files to the trash?' })
      expect(within(confirm).getByText(/7 of them show in pages/)).toBeVisible()
    } finally {
      for (const file of imported) {
        file.origin = 'upload'
        file.trash_with_page = false
      }
    }
  })

  it('opens a tapped file full screen on a phone', async () => {
    stubApi()
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === '(max-width: 820px)',
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    }))
    showFiles()

    const ledger = await screen.findByRole('tree', { name: 'Uploads' })
    fireEvent.click(within(ledger).getAllByText('fix-02.zip')[0]!)
    expect(await screen.findByRole('dialog', { name: 'Quick Look: fix-02.zip' })).toBeVisible()
    expect(screen.queryByRole('region', { name: 'Details of fix-02.zip' })).toBeNull()
  })

  it('speaks Italian', async () => {
    await i18n.changeLanguage('it')
    stubApi()
    showFiles()

    expect(await screen.findByText('18 file')).toBeVisible()
    expect(await screen.findByText('Caricamento doppio.')).toBeVisible()
    expect(screen.getByRole('searchbox', { name: 'Cerca per nome' })).toBeVisible()
  })
})
