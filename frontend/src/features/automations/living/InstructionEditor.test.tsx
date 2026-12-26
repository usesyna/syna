import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import '@/i18n'
import { InstructionEditor } from './InstructionEditor'

const { requests } = vi.hoisted(() => ({
  requests: { GET: vi.fn(), PATCH: vi.fn(), POST: vi.fn() },
}))
vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  return { ...actual, api: { ...actual.api, ...requests } }
})

it('sends the question alone, so that a shape saved meanwhile stays', async () => {
  for (const request of Object.values(requests)) {
    request.mockResolvedValue({ data: { id: 'rule' }, response: new Response() })
  }
  const onDone = vi.fn()
  const user = userEvent.setup()
  render(
    <QueryClientProvider client={new QueryClient()}>
      <InstructionEditor ruleId="rule" instruction="Vendors" onDone={onDone} />
    </QueryClientProvider>,
  )
  await user.type(screen.getByRole('textbox'), ' that are late')
  await user.click(screen.getByRole('button', { name: 'Save and refresh' }))

  await waitFor(() => expect(onDone).toHaveBeenCalledWith(true))
  const params = { path: { rule_id: 'rule' } }
  expect(requests.PATCH.mock.calls).toEqual([
    [
      '/api/v1/automation-rules/{rule_id}',
      { params, body: { living_block: { instruction: 'Vendors that are late' } } },
    ],
  ])
  expect(requests.POST).toHaveBeenCalledWith('/api/v1/automation-rules/{rule_id}/run', { params })
})
