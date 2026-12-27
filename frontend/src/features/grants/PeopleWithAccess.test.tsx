import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { Dialog, DialogContent } from '@/components/ui/Dialog'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { PeopleWithAccess } from './PeopleWithAccess'

const { get, put, patch, remove } = vi.hoisted(() => ({
  get: vi.fn(),
  put: vi.fn(),
  patch: vi.fn(),
  remove: vi.fn(),
}))
vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  return { ...actual, api: { ...actual.api, GET: get, PUT: put, PATCH: patch, DELETE: remove } }
})

const close = vi.fn()
const answer = (data: unknown) => Promise.resolve({ data, response: new Response() })
const owner = {
  user_id: 'ada',
  name: 'Ada',
  role: 'owner',
  external: false,
  reason: 'workspace_admin',
  grant: null,
}
const guest = {
  user_id: 'gina',
  name: 'Gina',
  external: true,
  reason: 'shared',
  grant: { access: 'read', include_inside: true, expires_at: null, expired: false, via: null },
}
const list = {
  people: [owner, guest],
  can_share_with_guests: true,
  can_share_with_members: false,
  can_remove: true,
}
const candidates = [{ user_id: 'gus', name: 'Gus', external: true, cleared: true }]

const project = {
  owner_id: null,
  people: [
    { user_id: 'ada', name: 'Ada', eligible: true, reader: true },
    { user_id: 'leo', name: 'Leo', eligible: true, reader: true },
    { user_id: 'mia', name: 'Mia', eligible: false, reader: false },
  ],
}

function open(access: object, kind = 'doc') {
  get.mockImplementation((path: string) =>
    answer(
      path.endsWith('/grant-candidates')
        ? candidates
        : path.endsWith('/privacy')
          ? project
          : access,
    ),
  )
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <MemoryRouter>
        <Toaster>
          <TooltipProvider>
            <Dialog open>
              <DialogContent aria-label="Share">
                <PeopleWithAccess page={{ id: 'page', kind }} onClose={close} />
              </DialogContent>
            </Dialog>
          </TooltipProvider>
        </Toaster>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

it('says why each person can see the page, and which ones are external', async () => {
  open(list)
  const [first, second] = await screen.findAllByRole('listitem')
  expect(first).toHaveTextContent('Gina')
  expect(first).toHaveTextContent('External')
  expect(first).toHaveTextContent('Can read · Pages inside too')
  expect(second).toHaveTextContent('Manages the workspace')
  expect(second).not.toHaveTextContent('External')
  expect(within(second!).queryByRole('button')).toBeNull()
})

it('shares to read, without the pages inside, unless somebody chooses more', async () => {
  put.mockReturnValue(answer(list))
  open(list)
  await userEvent.selectOptions(await screen.findByLabelText('Share with one person'), 'gus')
  await userEvent.click(screen.getByRole('button', { name: 'Share with Gus' }))
  await waitFor(() => expect(put).toHaveBeenCalledOnce())
  expect(put.mock.calls[0]![1]).toMatchObject({
    params: { path: { page_id: 'page', user_id: 'gus' } },
    body: { access: 'read', include_inside: false, expires_at: null },
  })
})

it('asks to confirm what was shared by somebody who no longer reads the page', async () => {
  put.mockReturnValue(answer(list))
  const stopped = { ...guest, grant: { ...guest.grant, stopped: true } }
  open({ ...list, people: [owner, stopped] })
  const [first] = await screen.findAllByRole('listitem')
  expect(first).toHaveTextContent('Stopped')
  await userEvent.click(screen.getByRole('button', { name: 'Confirm sharing with Gina' }))
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(put).toHaveBeenCalledOnce())
  expect(put.mock.calls[0]![1]).toMatchObject({ body: { access: 'read', include_inside: true } })
})

it('offers nothing to change to who may only look', async () => {
  open({ ...list, can_share_with_guests: false, can_remove: false })
  await screen.findAllByRole('listitem')
  expect(screen.queryByLabelText('Share with one person')).toBeNull()
  expect(screen.queryByRole('button', { name: /Gina/ })).toBeNull()
})

it('keeps a database for chosen people of the project, whose admins always read it', async () => {
  patch.mockReturnValue(answer({}))
  open({ ...list, can_limit: true, limited_to: null }, 'database')
  await userEvent.selectOptions(
    await screen.findByLabelText('Who in the project can open it'),
    'some',
  )
  await userEvent.click(await screen.findByRole('checkbox', { name: 'Leo' }))
  // Neither who manages it, nor who could not read it anyway.
  expect(screen.getAllByRole('checkbox')).toHaveLength(1)
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(patch).toHaveBeenCalledOnce())
  expect(patch.mock.calls[0]![1]).toMatchObject({ body: { restricted_to: ['leo'] } })
  await waitFor(() => expect(close).toHaveBeenCalledOnce())
})

it('counts those whose name is not for the reader', async () => {
  open({ ...list, hidden_people: 2 })
  expect(await screen.findByText("And 2 people you don't know.")).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: '4 people can see this' })).toBeInTheDocument()
})
