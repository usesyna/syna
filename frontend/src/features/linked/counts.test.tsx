import { act, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { refusal, showLinked } from './testLinked'

const COUNT = 'GET linked-servers/s1/notifications/count'

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('asks again for the unread notifications of a server that did not answer', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const { asked, answers } = showLinked('search', {
    [COUNT]: () => refusal(429, 'linked.too_many'),
  })
  const counts = () => asked.filter((call) => call.path.endsWith('/count')).length
  await waitFor(() => expect(counts()).toBe(1))
  await screen.findByRole('searchbox')
  answers[COUNT] = { total: 3 }
  await act(() => vi.advanceTimersByTimeAsync(5 * 60_000 + 1000))
  await waitFor(() => expect(counts()).toBe(2))
  expect(await screen.findByText('3')).toBeInTheDocument()
})
