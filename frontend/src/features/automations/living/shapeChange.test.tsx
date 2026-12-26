import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import '@/i18n'
import { ShapeMenu } from './BlockMenus'
import { setBlockUi } from './uiState'

const { requests, notify } = vi.hoisted(() => ({
  requests: { GET: vi.fn(), PATCH: vi.fn(), POST: vi.fn() },
  notify: vi.fn(),
}))
vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  return { ...actual, api: { ...actual.api, ...requests } }
})
vi.mock('@/lib/toast', () => ({ useToast: () => notify }))

const RULE = '/api/v1/automation-rules/{rule_id}'
const RUN = '/api/v1/automation-rules/{rule_id}/run'
const params = { path: { rule_id: 'rule' } }
const done = { data: {}, response: new Response() }

function show(client = new QueryClient()) {
  return render(
    <QueryClientProvider client={client}>
      <ShapeMenu ruleId="rule" shape="auto" updatedAt="2027-01-04T08:00:00Z" runs />
    </QueryClientProvider>,
  )
}

async function choose(name: string) {
  const user = userEvent.setup()
  await user.click(screen.getByRole('button', { name: /^Shape: / }))
  await user.click(screen.getByRole('menuitemradio', { name }))
}

beforeEach(() => {
  notify.mockReset()
  for (const request of Object.values(requests)) request.mockReset().mockResolvedValue(done)
  setBlockUi('rule', { menu: null, refresh: null })
})

describe('changing the shape of a living block', () => {
  it('sends the shape alone, never the rest of the rule as it was read', async () => {
    show()
    await choose('Table')
    await waitFor(() => expect(requests.POST).toHaveBeenCalledWith(RUN, { params }))
    expect(requests.PATCH.mock.calls).toEqual([
      [RULE, { params, body: { living_block: { shape: 'table' } } }],
    ])
    expect(requests.GET).not.toHaveBeenCalled()
  })

  it('takes one choice at a time, also when the block is drawn afresh meanwhile', async () => {
    let save: (answer: typeof done) => void = () => undefined
    requests.PATCH.mockReturnValueOnce(new Promise((resolve) => (save = resolve)))
    const client = new QueryClient()
    const first = show(client)
    await choose('Table')
    first.unmount()
    show(client)

    expect(screen.getByRole('button', { name: 'Shape: Table' })).toBeVisible()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Shape: Table' }))
    const other = screen.getByRole('menuitemradio', { name: 'Numbers' })
    expect(other).toHaveAttribute('aria-disabled', 'true')
    await user.keyboard('{Escape}')
    expect(requests.PATCH).toHaveBeenCalledTimes(1)

    save(done)
    await screen.findByRole('button', { name: 'Shape: Automatic' })
    await choose('Numbers')
    await waitFor(() => expect(requests.PATCH).toHaveBeenCalledTimes(2))
    expect(requests.PATCH.mock.lastCall).toEqual([
      RULE,
      { params, body: { living_block: { shape: 'numbers' } } },
    ])
  })

  it.each([
    { failing: 'PATCH' as const, title: "The shape couldn't be changed", runs: 0 },
    { failing: 'POST' as const, title: "The block couldn't be refreshed", runs: 1 },
  ])('says what failed when $failing fails', async ({ failing, title, runs }) => {
    requests[failing].mockResolvedValue({
      error: { detail: 'No', code: 'other' },
      response: new Response(null, { status: 500 }),
    })
    show()
    await choose('Table')
    await waitFor(() => expect(notify).toHaveBeenCalled())
    expect(notify.mock.calls).toEqual([[expect.objectContaining({ tone: 'error', title })]])
    expect(requests.POST).toHaveBeenCalledTimes(runs)
  })
})
