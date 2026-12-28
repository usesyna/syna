import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import { useCreateLivingBlock } from '../api'

afterEach(() => vi.restoreAllMocks())

const refused = (code: string) =>
  ({
    error: { detail: 'Refused', code, params: {} },
    response: new Response(null, { status: 422 }),
  }) as never

const client = new QueryClient()
const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={client}>{children}</QueryClientProvider>
)

it('waits for the page to be saved with the line the block goes after', async () => {
  const post = vi
    .spyOn(api, 'POST')
    .mockResolvedValueOnce(refused('automation_rule.block_not_found'))
    .mockResolvedValue({ data: { id: 'rule' }, response: new Response() } as never)
  const { result } = renderHook(() => useCreateLivingBlock('page'), { wrapper })
  result.current.mutate({ instruction: 'Risks' } as never)
  await waitFor(() => expect(result.current.isSuccess).toBe(true), { timeout: 3000 })
  expect(post).toHaveBeenCalledTimes(2)
})

it('says any other refusal at once', async () => {
  const post = vi.spyOn(api, 'POST').mockResolvedValue(refused('project.not_found'))
  const { result } = renderHook(() => useCreateLivingBlock('page'), { wrapper })
  result.current.mutate({ instruction: 'Risks' } as never)
  await waitFor(() => expect(result.current.isError).toBe(true))
  expect(post).toHaveBeenCalledTimes(1)
})
