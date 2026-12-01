import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { PropsWithChildren } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { forgetBriefingSummaries, useWriteBriefingSummary } from './api'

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

it('keeps no summary from before a change of access, written or still being written', async () => {
  let answer: (response: Response) => void = () => {}
  let asked = 0
  vi.stubGlobal('fetch', () => {
    asked++
    return new Promise<Response>((resolve) => (answer = resolve))
  })
  const client = new QueryClient()
  const request = { userId: 'ada', day: '2026-12-01', language: 'en', snoozed: [] } as const
  const key = ['briefing-summary', 'ada', '2026-12-01', 'en', []]
  const cached = {
    state: 'ready',
    sentences: [{ text: 'The memo changed.', cites: [{ kind: 'page', id: 'plan' }] }],
  }
  client.setQueryData(key, cached)
  const { result } = renderHook(() => useWriteBriefingSummary(), {
    wrapper: ({ children }: PropsWithChildren) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  })
  act(() => result.current.mutate(request))
  await waitFor(() => expect(asked).toBe(1))
  // Access changes while the summary is being written: the cached one goes at once.
  forgetBriefingSummaries(client)
  expect(client.getQueryData(key)).toBeUndefined()
  answer(Response.json(cached))
  await waitFor(() => expect(result.current.isSuccess).toBe(true))
  // The answer began before the change: the summary is read again from the server instead.
  expect(client.getQueryData(key)).toBeUndefined()
  expect(client.getQueryState(key)?.isInvalidated).toBe(true)
  client.clear()
})
