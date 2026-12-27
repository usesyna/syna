import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { ToastProvider } from '@/components/ui/Toast'
import { AskForAccess } from './AskForAccess'
import { RequestCard } from './RequestCard'
import type { AccessRequest } from './api'

const workspace = { id: 'w', slug: 'acme', time_zone: 'Europe/Rome' } as Workspace
const request = {
  id: 'r',
  workspace_id: 'w',
  kind: 'page',
  title: 'Prices',
  path: '/w/acme/p/sales/pages/p',
  project_name: 'Sales',
  level_rank: 10,
  person: {
    user_id: 'u',
    name: 'Rosa',
    email: 'rosa@acme.test',
    is_external: false,
    is_guest: false,
  },
  note: 'For the offer',
  created_at: '2026-12-01T10:00:00Z',
  blocked: null,
  whole_project: true,
  raises_clearance: false,
  can_end: true,
  shown: 'one',
  groups: [{ id: 'g', name: 'Sales team' }],
} as AccessRequest

const sent: { url: string; body: unknown }[] = []
let shown: AccessRequest
let answers: Response[]

beforeEach(() => {
  sent.length = 0
  shown = request
  answers = []
  vi.stubGlobal('fetch', async (input: Request) => {
    const { pathname } = new URL(input.url)
    if (input.method === 'POST') {
      sent.push({ url: pathname, body: await input.json() })
      return answers.shift() ?? new Response(null, { status: 204 })
    }
    if (pathname.endsWith('/access-requests/r')) return Response.json(shown)
    return Response.json([])
  })
})
afterEach(() => vi.unstubAllGlobals())

function show(children: React.ReactNode, at = '/') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[at]}>
        <ToastProvider>{children}</ToastProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

it('asks for the address, without a question mark of what is there', async () => {
  answers = [new Response(null, { status: 202 })]
  show(<AskForAccess />, '/w/acme/p/sales?thread=1')
  await userEvent.click(screen.getByRole('button', { name: 'Ask for access' }))
  await userEvent.type(screen.getByRole('textbox'), ' For the offer ')
  await userEvent.click(screen.getByRole('button', { name: 'Send the request' }))
  expect(await screen.findByRole('status')).toHaveTextContent(/^Request sent\. If there is/)
  expect(sent).toEqual([
    { url: '/api/v1/access-requests', body: { path: '/w/acme/p/sales', note: 'For the offer' } },
  ])
})

it('says that letting them read a page opens its project, and gives it', async () => {
  show(<RequestCard id="r" workspace={workspace} />)
  expect(await screen.findByText(/all of Sales/)).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Let them in' }))
  await waitFor(() => expect(screen.getAllByText('Rosa can open it now').length).toBeGreaterThan(0))
  expect(sent[0]!.body).toEqual({ answer: 'read', shown: 'one', ends_on: null })
})

it('shows what a group gives before adding to it', async () => {
  answers = [
    Response.json(
      {
        code: 'group.confirmation_required',
        detail: '',
        params: {
          change: {
            confirm: 'seen',
            effects: [
              {
                gains: true,
                what: 'project',
                role: 'viewer',
                clearance_rank: null,
                action: null,
                project_id: 'p',
                project_name: 'Sales',
                user_ids: ['u'],
              },
            ],
          },
        },
      },
      { status: 409 },
    ),
  ]
  show(<RequestCard id="r" workspace={workspace} />)
  await userEvent.click(await screen.findByRole('radio', { name: /Sales team/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Add to the group' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Yes, add them' }))
  expect(sent.map(({ body }) => (body as { confirm: string | null }).confirm)).toEqual([
    null,
    'seen',
  ])
})

it('shows again what changed meanwhile, to be chosen once more', async () => {
  answers = [Response.json({ code: 'access_request.changed', detail: '' }, { status: 409 })]
  show(<RequestCard id="r" workspace={workspace} />)
  const give = await screen.findByRole('button', { name: 'Let them in' })
  shown = { ...request, shown: 'two', raises_clearance: true }
  await userEvent.click(give)
  expect(await screen.findByText(/also raises the confidentiality limit of Rosa/)).toBeVisible()
  expect(screen.getByRole('alert')).toHaveTextContent(/changed/)
  expect(screen.getByRole('button', { name: 'Let them in' })).toBeDisabled()
  await userEvent.click(screen.getByRole('radio', { name: /Let them read it/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Let them in' }))
  await waitFor(() => expect(sent[1]?.body).toMatchObject({ answer: 'read', shown: 'two' }))
})

it('only offers a no when nothing can be given, and says why', async () => {
  shown = { ...request, blocked: 'limit', groups: [], can_end: false }
  show(<RequestCard id="r" workspace={workspace} />)
  expect(await screen.findByText(/above the confidentiality limit of Rosa/)).toBeVisible()
  expect(screen.queryByRole('radio')).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'No' }))
  await waitFor(() => expect(sent[0]!.body).toEqual({ answer: 'no' }))
})
