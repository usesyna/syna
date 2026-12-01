import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { PropsWithChildren } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { useWriteBriefingSummary } from './api'

afterEach(async () => {
  vi.unstubAllGlobals()
  await i18n.changeLanguage('en')
})

it('fills the summary of the request it answers, whatever changed meanwhile', async () => {
  await i18n.changeLanguage('it')
  let answer: (response: Response) => void = () => {}
  const asked: string[] = []
  vi.stubGlobal('fetch', (request: Request) => {
    asked.push(new URL(request.url).searchParams.get('language') ?? '')
    return new Promise<Response>((resolve) => (answer = resolve))
  })
  const client = new QueryClient()
  const { result } = renderHook(() => useWriteBriefingSummary(), {
    wrapper: ({ children }: PropsWithChildren) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  })
  act(() =>
    result.current.mutate({ userId: 'ada', day: '2026-12-01', language: 'it', snoozed: [] }),
  )
  await waitFor(() => expect(asked).toEqual(['it']))
  // The interface moves to English while the summary is being written.
  await act(() => i18n.changeLanguage('en'))
  const summary = { state: 'ready', sentences: [] }
  answer(Response.json(summary))
  await waitFor(() =>
    expect(client.getQueryData(['briefing-summary', 'ada', '2026-12-01', 'it', []])).toEqual(
      summary,
    ),
  )
  expect(client.getQueryData(['briefing-summary', 'ada', '2026-12-01', 'en', []])).toBeUndefined()
  client.clear()
})
