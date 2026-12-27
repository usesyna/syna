import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ReferencesContext } from '@/features/pages/editor/references'
import type { ReferencesValue } from '@/features/pages/editor/references'
import type { PageEditor } from '@/features/pages/editor/schema'
import { queryKeys } from '@/api/hooks'
import { clearSessionData } from '@/api/session'
import i18n from '@/i18n'
import type { SyncedBlock } from './api'
import { syncedBlockKeys } from './api'
import { changedLines, splitLine } from './content'
import { syncedBlockSpec, SyncedBlockSlot, SyncedBlockView } from './SyncedBlock'
import { SyncedBlockPreview } from './preview'
import { SyncedBlockPicker } from './SyncedBlockHost'
import { forSession, setSyncedUi } from './state'

const block: SyncedBlock = {
  id: 'block',
  title: 'Status on 20 November',
  lines: ['Launch date: 3 February', 'Pricing under review'],
  version: 2,
  updated_at: '2026-11-20T10:42:00Z',
  source: { page_id: 'origin', title: 'Launch status', level_rank: 20 },
  can_edit: true,
  shown_in: [{ page_id: 'origin', title: 'Launch status' }],
}

let requests: { method: string; path: string; body: unknown }[] = []

/** Where the block is shown in these tests: no page around it, for the person "me". */
const PLACE = { session: 'me', hostId: '', containerId: 'container', blockId: 'block' }
const ME = { user: { id: 'me' }, workspaces: [] }

beforeEach(async () => {
  await i18n.changeLanguage('en')
  requests = []
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function show(
  answer: (path: string, method: string) => Response,
  data?: SyncedBlock,
  readAt = Date.now(),
  at = '/pages/host',
) {
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname === '/api/v1/auth/me') return Response.json(ME)
    const body = request.method === 'GET' ? null : await request.json()
    requests.push({ method: request.method, path: url.pathname, body })
    // No server answers in the millisecond the visit began, which would count as from before.
    await new Promise((resolve) => setTimeout(resolve, 2))
    return answer(url.pathname, request.method)
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, ME)
  if (data) client.setQueryData(syncedBlockKeys.block(data.id), data, { updatedAt: readAt })
  const editor = { isEditable: true, replaceBlocks: vi.fn(), removeBlocks: vi.fn() }
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[at]}>
        <SyncedBlockView
          blockId="container"
          id={data?.id ?? 'block'}
          editor={editor as unknown as PageEditor}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return editor
}

it('registers a block that keeps only the id', () => {
  const spec = syncedBlockSpec()
  expect(spec.config.type).toBe('syncedBlock')
  expect(Object.keys(spec.config.propSchema)).toEqual(['syncedBlockId'])
})

it('shows the content with the label of each line in bold', async () => {
  show(() => Response.json(block), block)
  expect(await screen.findByText('Status on 20 November')).toBeInTheDocument()
  expect(screen.getByText('Launch date:').tagName).toBe('B')
  expect(screen.getByText('Pricing under review')).toBeInTheDocument()
  expect(screen.getByText('Synced')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Launch status' })).toBeInTheDocument()
})

it('says the block is not available, and nothing else, to a reader of the page alone', async () => {
  show(() =>
    Response.json({ detail: 'x', code: 'synced_block.not_found', params: {} }, { status: 404 }),
  )
  expect(await screen.findByText('Not available to you')).toBeInTheDocument()
  expect(screen.getByText("You don't have access to what is shown here.")).toBeInTheDocument()
  expect(screen.queryByText('Launch status')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Synced block options' })).toBeNull()
})

it('saves an edit to the original from the version it started from', async () => {
  const saved = { ...block, title: 'Status', lines: ['One', 'Two'], version: 3 }
  show((_, method) => Response.json(method === 'PUT' ? saved : block), block)
  setSyncedUi(PLACE, {
    draft: { title: block.title, lines: block.lines.join('\n'), baseVersion: 2 },
  })
  expect(await screen.findByText('Editing the original')).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Block title'), { target: { value: 'Status' } })
  fireEvent.change(screen.getByLabelText('Block list'), { target: { value: 'One\nTwo' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
  await waitFor(() => expect(screen.queryByLabelText('Block title')).toBeNull())
  const put = requests.find((request) => request.method === 'PUT')
  expect(put).toEqual({
    method: 'PUT',
    path: '/api/v1/synced-blocks/block',
    body: { title: 'Status', lines: ['One', 'Two'], base_version: 2 },
  })
  expect(screen.getByText('One')).toBeInTheDocument()
})

it('keeps the draft when the save is refused', async () => {
  show(
    (_, method) =>
      method === 'PUT'
        ? Response.json(
            { detail: 'x', code: 'synced_block.version_conflict', params: {} },
            { status: 409 },
          )
        : Response.json(block),
    block,
  )
  setSyncedUi(PLACE, { draft: { title: 'Mine', lines: '', baseVersion: 1 } })
  fireEvent.click(await screen.findByRole('button', { name: 'Save changes' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Someone changed the block')
  expect(screen.getByLabelText('Block title')).toHaveValue('Mine')
  setSyncedUi(PLACE, { draft: null })
})

it('unsyncs through the server, which writes the text it checked into the page', async () => {
  const editor = show(
    (path, method) =>
      path.endsWith('/detach')
        ? Response.json(method === 'POST' ? { page_version: 7 } : { allowed: true, reason: null })
        : Response.json(block),
    { ...block, shown_in: [] },
  )
  setSyncedUi(PLACE, { dialog: 'detach' })
  fireEvent.click(await screen.findByRole('button', { name: 'Unsync here' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(requests.find((request) => request.method === 'POST')).toEqual({
    method: 'POST',
    path: '/api/v1/synced-blocks/block/detach',
    body: { page_id: '', container_id: 'container', base_version: 2 },
  })
  // The browser never writes the content into the page itself.
  expect(editor.replaceBlocks).not.toHaveBeenCalled()
})

it('tells why when the page was published between the check and the unsync', async () => {
  show(
    (path, method) =>
      path.endsWith('/detach')
        ? method === 'POST'
          ? Response.json(
              { detail: 'x', code: 'synced_block.detach_refused', params: { reason: 'public' } },
              { status: 409 },
            )
          : Response.json({ allowed: true, reason: null })
        : Response.json(block),
    block,
  )
  setSyncedUi(PLACE, { dialog: 'detach' })
  fireEvent.click(await screen.findByRole('button', { name: 'Unsync here' }))
  expect(await screen.findByText('This page is public')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Unsync here' })).toBeNull()
  setSyncedUi(PLACE, { dialog: null })
})

it('refuses to unsync on a page with a wider audience', async () => {
  const editor = show(
    (path) =>
      path.endsWith('/detach')
        ? Response.json({ allowed: false, reason: 'audience' })
        : Response.json(block),
    block,
  )
  setSyncedUi(PLACE, { dialog: 'detach' })
  expect(await screen.findByText('This page has a wider audience')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Unsync here' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Keep synced' }))
  expect(editor.replaceBlocks).not.toHaveBeenCalled()
})

it('splits a label off a line and compares revisions line by line', () => {
  expect(splitLine('Risk: SSO')).toEqual(['Risk:', ' SSO'])
  expect(splitLine(':no label')).toEqual(['', ':no label'])
  expect(
    changedLines({ title: 'T', lines: ['a', 'c'] }, { title: 'T', lines: ['a', 'b'] }),
  ).toEqual({
    title: [],
    lines: [
      { kind: 'removed', text: 'b' },
      { kind: 'added', text: 'c' },
    ],
  })
})

it('tells a move, a removed duplicate and a new title apart from no change', () => {
  const moved = changedLines({ title: 'T', lines: ['b', 'a'] }, { title: 'T', lines: ['a', 'b'] })
  expect(moved.lines).toHaveLength(2)
  expect(
    changedLines({ title: 'T', lines: ['a'] }, { title: 'T', lines: ['a', 'a'] }).lines,
  ).toEqual([{ kind: 'removed', text: 'a' }])
  expect(changedLines({ title: 'New', lines: ['a'] }, { title: 'Old', lines: ['a'] })).toEqual({
    title: [
      { kind: 'removed', text: 'Old' },
      { kind: 'added', text: 'New' },
    ],
    lines: [],
  })
  // A title that becomes a line is not the same text unchanged.
  expect(
    changedLines({ title: '', lines: ['Status'] }, { title: 'Status', lines: [] }).title,
  ).toEqual([{ kind: 'removed', text: 'Status' }])
})

const revision = (version: number, lines: string[]) => ({
  id: `revision-${version}`,
  version,
  title: block.title,
  lines,
  author_name: 'Sara',
  created_at: '2026-11-20T10:42:00Z',
})

it('restores an older text over the version the history was read at', async () => {
  const revisions = [revision(3, ['C']), revision(2, ['B']), revision(1, ['A'])]
  show(
    (path, method) =>
      path.endsWith('/revisions')
        ? Response.json({ version: 3, revisions })
        : Response.json(method === 'POST' ? { ...block, version: 4 } : block),
    block,
  )
  setSyncedUi(PLACE, { dialog: 'versions' })
  const versions = await screen.findAllByRole('button', { pressed: false })
  fireEvent.click(versions[0]!)
  fireEvent.click(screen.getByRole('button', { name: 'Restore this text' }))
  await waitFor(() => expect(requests.some((request) => request.method === 'POST')).toBe(true))
  expect(requests.find((request) => request.method === 'POST')).toEqual({
    method: 'POST',
    path: '/api/v1/synced-blocks/block/revisions/revision-2/restore',
    body: { base_version: 3 },
  })
  setSyncedUi(PLACE, { dialog: null })
})

it('restores the newest text shown when the version now is one it cannot read', async () => {
  // Version 4 was written while the original was more confidential than this person reads.
  show(
    (path, method) =>
      path.endsWith('/revisions')
        ? Response.json({ version: 4, revisions: [revision(3, ['C']), revision(2, ['B'])] })
        : Response.json(method === 'POST' ? { ...block, version: 5 } : block),
    block,
  )
  setSyncedUi(PLACE, { dialog: 'versions' })
  fireEvent.click(await screen.findByRole('button', { name: 'Restore this text' }))
  await waitFor(() => expect(requests.some((request) => request.method === 'POST')).toBe(true))
  expect(requests.find((request) => request.method === 'POST')).toEqual({
    method: 'POST',
    path: '/api/v1/synced-blocks/block/revisions/revision-3/restore',
    body: { base_version: 4 },
  })
  setSyncedUi(PLACE, { dialog: null })
})

it('calls only the first version of the block its creation', async () => {
  // The oldest of a long history is not the block as it was made.
  show(
    (path) =>
      path.endsWith('/revisions')
        ? Response.json({ version: 52, revisions: [revision(52, ['B']), revision(51, ['A'])] })
        : Response.json(block),
    block,
  )
  setSyncedUi(PLACE, { dialog: 'versions' })
  expect(await screen.findAllByText('Shared text changed')).toHaveLength(2)
  expect(screen.queryByText('Block created')).toBeNull()
  setSyncedUi(PLACE, { dialog: null })
})

it('keeps a draft only where it was written, for whoever wrote it', async () => {
  show(() => Response.json(block), block)
  // Another page (a copy keeps the ids of its blocks), another synced block shown by the same
  // block of the page, another person: none of them shows the draft.
  for (const elsewhere of [
    { ...PLACE, hostId: 'copy' },
    { ...PLACE, blockId: 'other' },
    { ...PLACE, session: 'someone else' },
  ]) {
    act(() => setSyncedUi(elsewhere, { draft: { title: 'Private', lines: '', baseVersion: 2 } }))
    expect(screen.queryByLabelText('Block title')).toBeNull()
  }
  // Someone else signed in dropped what was kept for the person before.
  act(() => setSyncedUi(PLACE, { draft: { title: 'Mine', lines: '', baseVersion: 2 } }))
  expect(await screen.findByLabelText('Block title')).toHaveValue('Mine')
  act(() => forSession('someone else'))
  expect(screen.queryByLabelText('Block title')).toBeNull()
  act(() => forSession('me'))
  expect(screen.queryByLabelText('Block title')).toBeNull()
})

it('drops every draft when the session ends, even when the same person signs in again', async () => {
  show(() => Response.json(block), block)
  act(() => setSyncedUi(PLACE, { draft: { title: 'Mine', lines: '', baseVersion: 2 } }))
  expect(await screen.findByLabelText('Block title')).toHaveValue('Mine')
  cleanup()
  // Signed out with no block on screen, then signed in again as the same person.
  clearSessionData(new QueryClient())
  show(() => Response.json(block), block)
  expect(await screen.findByText('Status on 20 November')).toBeInTheDocument()
  expect(screen.queryByLabelText('Block title')).toBeNull()
})

it('shows a content read long ago only once the server confirms it again', async () => {
  // Read on another page a while ago; access to the original was revoked since.
  show(
    () =>
      Response.json({ detail: 'x', code: 'synced_block.not_found', params: {} }, { status: 404 }),
    block,
    Date.now() - 60_000,
  )
  expect(screen.queryByText('Status on 20 November')).toBeNull()
  expect(await screen.findByText('Not available to you')).toBeInTheDocument()
  expect(screen.queryByText('Status on 20 November')).toBeNull()
})

it('shows nothing read before this visit of the page, even a second before', async () => {
  // Read a second ago on another visit; access to the original was revoked since.
  show(
    () =>
      Response.json({ detail: 'x', code: 'synced_block.not_found', params: {} }, { status: 404 }),
    block,
    Date.now() - 1000,
  )
  expect(screen.queryByText('Status on 20 November')).toBeNull()
  expect(await screen.findByText('Not available to you')).toBeInTheDocument()
  expect(screen.queryByText('Status on 20 November')).toBeNull()
})

it('reads the history again each time it opens, showing nothing kept from before', async () => {
  let answered = 0
  show((path) => {
    if (!path.endsWith('/revisions')) return Response.json(block)
    answered += 1
    return answered === 1
      ? Response.json({ version: 1, revisions: [revision(1, ['Kept from before'])] })
      : Response.json({ detail: 'x', code: 'synced_block.not_found', params: {} }, { status: 404 })
  }, block)
  act(() => setSyncedUi(PLACE, { dialog: 'versions' }))
  expect(await screen.findByText('Kept from before')).toBeInTheDocument()
  act(() => setSyncedUi(PLACE, { dialog: null }))
  act(() => setSyncedUi(PLACE, { dialog: 'versions' }))
  expect(screen.queryByText('Kept from before')).toBeNull()
  expect(
    await screen.findByText("You don't have access to what is shown here."),
  ).toBeInTheDocument()
  expect(screen.queryByText('Kept from before')).toBeNull()
  act(() => setSyncedUi(PLACE, { dialog: null }))
})

it('lists in the picker only what it read since it opened', async () => {
  let answered = 0
  vi.stubGlobal('fetch', async (request: Request) => {
    if (!new URL(request.url).pathname.endsWith('/synced-blocks')) return Response.json([])
    answered += 1
    return answered === 1
      ? Response.json([{ id: 'block', title: 'Kept from before', source: block.source }])
      : new Promise<Response>(() => {})
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const open = () =>
    render(
      <QueryClientProvider client={client}>
        <SyncedBlockPicker workspaceId="acme" onClose={() => {}} onPick={() => {}} />
      </QueryClientProvider>,
    )
  const first = open()
  expect(await screen.findByText('Kept from before')).toBeInTheDocument()
  first.unmount()
  open()
  await waitFor(() => expect(answered).toBe(2))
  expect(screen.queryByText('Kept from before')).toBeNull()
})

it('shows only a reference, asking nothing, while the instance keeps synced blocks off', () => {
  vi.stubGlobal('fetch', async (request: Request) => {
    requests.push({ method: request.method, path: new URL(request.url).pathname, body: null })
    return Response.json({ capabilities: [] })
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.instance, { capabilities: [] })
  render(
    <QueryClientProvider client={client}>
      <SyncedBlockSlot blockId="container" id="block" editor={{} as PageEditor} />
    </QueryClientProvider>,
  )
  expect(screen.getByText('Synced blocks are turned off on this instance.')).toBeInTheDocument()
  expect(requests.filter((request) => request.path.includes('synced-blocks'))).toEqual([])
})

it("shows a read-only reference in a past version of the page, without today's text", () => {
  vi.stubGlobal('fetch', async (request: Request) => {
    requests.push({ method: request.method, path: new URL(request.url).pathname, body: null })
    return Response.json(block)
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.instance, { capabilities: ['synced_blocks'] })
  client.setQueryData(syncedBlockKeys.block('block'), block)
  render(
    <QueryClientProvider client={client}>
      <SyncedBlockPreview.Provider value>
        <SyncedBlockSlot blockId="container" id="block" editor={{} as PageEditor} />
      </SyncedBlockPreview.Provider>
    </QueryClientProvider>,
  )
  expect(
    screen.getByText('A past version shows where the block was, not what it said.'),
  ).toBeInTheDocument()
  expect(screen.queryByText('Status on 20 November')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Synced block options' })).toBeNull()
  expect(requests.filter((request) => request.path.includes('synced-blocks'))).toEqual([])
})

it('opens the history of the original from a past version, read only and only for its readers', async () => {
  let readable = true
  vi.stubGlobal('fetch', async (request: Request) => {
    const path = new URL(request.url).pathname
    requests.push({ method: request.method, path, body: null })
    return readable
      ? Response.json({ version: 2, revisions: [revision(2, ['B']), revision(1, ['A'])] })
      : Response.json({ detail: 'x', code: 'synced_block.not_found', params: {} }, { status: 404 })
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.instance, { capabilities: ['synced_blocks'] })
  render(
    <QueryClientProvider client={client}>
      <SyncedBlockPreview.Provider value>
        <SyncedBlockSlot blockId="container" id="block" editor={{} as PageEditor} />
      </SyncedBlockPreview.Provider>
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Versions of the block' }))
  expect(await screen.findAllByText('Shared text changed')).toHaveLength(1)
  fireEvent.click((await screen.findAllByRole('button', { pressed: false }))[0]!)
  expect(screen.queryByRole('button', { name: 'Restore this text' })).toBeNull()
  expect(requests.map((request) => request.path)).toEqual(['/api/v1/synced-blocks/block/revisions'])
  // Who cannot read the original learns nothing of it.
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))
  readable = false
  fireEvent.click(screen.getByRole('button', { name: 'Versions of the block' }))
  expect(
    await screen.findByText("You don't have access to what is shown here."),
  ).toBeInTheDocument()
})

it('copies a link to the place of the block on the page, and brings that place into view', async () => {
  const writeText = vi.fn(async () => {})
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
  const scrolled: string[] = []
  Element.prototype.scrollIntoView = function (this: Element) {
    scrolled.push(this.id)
  }
  vi.stubGlobal('fetch', async (request: Request) =>
    new URL(request.url).pathname === '/api/v1/auth/me'
      ? Response.json(ME)
      : Response.json(new URL(request.url).pathname.includes('synced') ? block : []),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, ME)
  const references = { pageId: 'host', workspace: { id: 'acme' }, canEdit: true }
  const editor = { isEditable: true } as unknown as PageEditor
  // The page shows the same block twice: each place has its own address.
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/pages/host#synced-second']}>
        <ReferencesContext.Provider value={references as unknown as ReferencesValue}>
          <SyncedBlockView blockId="first" id="block" editor={editor} />
          <SyncedBlockView blockId="second" id="block" editor={editor} />
        </ReferencesContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  expect(scrolled).toEqual(['synced-second'])
  const [, second] = await screen.findAllByRole('button', { name: 'Synced block options' })
  fireEvent.pointerDown(second!, { button: 0, ctrlKey: false })
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Copy link to block' }))
  await waitFor(() => expect(writeText).toHaveBeenCalled())
  expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/pages/host#synced-second`)
})
