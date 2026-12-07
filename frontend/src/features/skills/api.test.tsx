import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import { useSkills } from './api'
import { stubApi, summary } from './fixtures'

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

describe('useSkills', () => {
  it('keeps the rows of a search in the same project, never of another project', async () => {
    let answerB: (value: Response) => void = () => {}
    stubApi({
      'GET /api/v1/projects/a/skills': [summary({ id: 'in-a', project_id: 'a' })],
      'GET /api/v1/projects/a/skills?q=notes': () => new Promise<Response>(() => {}),
      'GET /api/v1/projects/b/skills': () =>
        new Promise<Response>((resolve) => {
          answerB = resolve
        }),
    })
    const { result, rerender } = renderHook(
      ({ projectId, q }: { projectId: string; q: string }) => useSkills(projectId, q),
      { wrapper, initialProps: { projectId: 'a', q: '' } },
    )
    await waitFor(() => expect(result.current.data?.map((item) => item.id)).toEqual(['in-a']))

    rerender({ projectId: 'a', q: 'notes' })
    expect(result.current.isPlaceholderData).toBe(true)
    expect(result.current.data?.map((item) => item.id)).toEqual(['in-a'])

    rerender({ projectId: 'b', q: '' })
    expect(result.current.data).toBeUndefined()
    expect(result.current.isPending).toBe(true)
    answerB(Response.json([summary({ id: 'in-b', project_id: 'b' })]))
    await waitFor(() => expect(result.current.data?.map((item) => item.id)).toEqual(['in-b']))
  })
})
