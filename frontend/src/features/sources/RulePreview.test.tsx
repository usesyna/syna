import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { deferred } from '@/test-utils'

// The API client keeps the fetch it was made with: replace it before anything is imported.
const fetchMock = vi.hoisted(() => {
  const mock = vi.fn<(input: Request) => Promise<Response>>()
  globalThis.fetch = mock as unknown as typeof fetch
  return mock
})
import { useRoutingPreview } from './api'
import { PreviewExamples, PreviewSummary } from './Routing'

beforeAll(async () => {
  await i18n.changeLanguage('en')
})

afterEach(() => {
  fetchMock.mockReset()
})

function answer(matched: number, examples: string[]) {
  return new Response(JSON.stringify({ checked: 10, matched, taken_first: 0, examples }), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })
}

function Composer({ text }: { text: string }) {
  const preview = useRoutingPreview('connection', { text_contains: text }, true)
  return (
    <>
      <PreviewSummary active preview={preview} />
      <PreviewExamples preview={preview} />
    </>
  )
}

describe('the preview of a rule being typed', () => {
  it('says it is checking until the answer for the current text arrives', async () => {
    const second = deferred<Response>()
    fetchMock.mockResolvedValueOnce(answer(2, ['Deploy notes'])).mockReturnValueOnce(second.promise)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { rerender } = render(
      <QueryClientProvider client={client}>
        <Composer text="deploy" />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Would take 2 of the latest 10 items.')).toBeTruthy()

    rerender(
      <QueryClientProvider client={client}>
        <Composer text="deploy cache" />
      </QueryClientProvider>,
    )

    expect(await screen.findByText('Checking the latest items…')).toBeTruthy()
    expect(screen.queryByText('Would take 2 of the latest 10 items.')).toBeNull()
    // What the last text took is faded and marked busy, not shown as what this one takes.
    expect(screen.getByText('Deploy notes').closest('[aria-busy]')?.getAttribute('aria-busy')).toBe(
      'true',
    )

    second.resolve(answer(1, ['Cache rollout']))
    expect(await screen.findByText('Would take 1 of the latest 10 items.')).toBeTruthy()
    expect(screen.queryByText('Deploy notes')).toBeNull()
    expect(
      screen.getByText('Cache rollout').closest('[aria-busy]')?.getAttribute('aria-busy'),
    ).toBe('false')
  })
})
