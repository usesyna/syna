import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { deferred } from '@/test-utils'
import { pageKeys, usePage } from '../api'
import type { PageOut } from '../api'
import { useTitleFocus } from './holdTyping'
import { TitleField } from './TitleField'

const notify = vi.hoisted(() => vi.fn())
vi.mock('@/lib/toast', () => ({ useToast: () => notify }))

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  notify.mockClear()
})

function setup(write: (body: unknown) => Promise<void>) {
  vi.useFakeTimers()
  let server = { id: 'note', title: 'Original' } as PageOut
  const fetch = vi.fn(async (request: Request) => {
    if (request.method === 'PATCH') {
      const body = await request.json()
      await write(body)
      server = { ...server, ...body }
    }
    return Response.json(server)
  })
  vi.stubGlobal('fetch', fetch)
  const client = new QueryClient()
  client.setQueryData(pageKeys.page(server.id), server)
  const onPendingChange = vi.fn()

  function PageTitle() {
    const { data: page } = usePage('note')
    // Enter hands the cursor to a body that is still loading, as on a page.
    const { requestFocus } = useTitleFocus()
    return (
      <TitleField page={page!} editable onEnter={requestFocus} onPendingChange={onPendingChange} />
    )
  }

  render(
    <QueryClientProvider client={client}>
      <PageTitle />
    </QueryClientProvider>,
  )
  const title = screen.getByRole('textbox')
  act(() => title.focus())
  return { title, onPendingChange, client, key: pageKeys.page(server.id) }
}

it.each(['Enter', 'blur'])(
  'keeps a failed autosave pending and retries it on %s',
  async (retry) => {
    const write = vi.fn().mockRejectedValueOnce(new Error('Connection dropped'))
    const { title, onPendingChange, client, key } = setup(write)
    fireEvent.change(title, { target: { value: 'Revised' } })
    await act(() => vi.advanceTimersByTimeAsync(601))
    expect(notify).toHaveBeenCalledTimes(1)
    expect(onPendingChange).toHaveBeenLastCalledWith(true)
    expect(title).toHaveValue('Revised')
    expect(client.getQueryData(key)).toMatchObject({ title: 'Original' })

    if (retry === 'Enter') fireEvent.keyDown(title, { key: retry })
    else act(() => title.blur())
    await act(() => vi.advanceTimersByTimeAsync(5))
    expect(write.mock.calls).toEqual([[{ title: 'Revised' }], [{ title: 'Revised' }]])
    expect(onPendingChange).toHaveBeenLastCalledWith(false)
    expect(client.getQueryData(key)).toMatchObject({ title: 'Revised' })
  },
)

it('keeps a reversal in the title while the earlier rename is still saving', async () => {
  const first = deferred()
  const second = deferred()
  const write = vi.fn().mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
  const { title, onPendingChange, client, key } = setup(write)

  fireEvent.change(title, { target: { value: 'Revised' } })
  fireEvent.keyDown(title, { key: 'Enter' })
  await act(() => vi.advanceTimersByTimeAsync(5))
  act(() => title.focus())
  fireEvent.change(title, { target: { value: 'Original' } })
  act(() => title.blur())
  expect(write.mock.calls).toEqual([[{ title: 'Revised' }]])

  first.resolve()
  await act(() => vi.advanceTimersByTimeAsync(5))
  // The reversal still waiting to be stored stays on show over the confirmed rename.
  expect(client.getQueryData(key)).toMatchObject({ title: 'Original' })
  expect(title).toHaveValue('Original')
  expect(write.mock.calls).toEqual([[{ title: 'Revised' }], [{ title: 'Original' }]])

  second.resolve()
  await act(() => vi.advanceTimersByTimeAsync(5))
  expect(onPendingChange).toHaveBeenLastCalledWith(false)
  expect(client.getQueryData(key)).toMatchObject({ title: 'Original' })
  expect(title).toHaveValue('Original')
})

it('saves a rename once when Enter hands the cursor to the body before the autosave', async () => {
  const write = vi.fn().mockResolvedValue(undefined)
  const { title, onPendingChange, client, key } = setup(write)
  fireEvent.change(title, { target: { value: 'Revised' } })
  fireEvent.keyDown(title, { key: 'Enter' })
  expect(document.activeElement).not.toBe(title)
  await act(() => vi.advanceTimersByTimeAsync(601))
  expect(write.mock.calls).toEqual([[{ title: 'Revised' }]])
  expect(onPendingChange).toHaveBeenLastCalledWith(false)
  expect(client.getQueryData(key)).toMatchObject({ title: 'Revised' })
})

it('tries a failed rename again after Enter handed the cursor on', async () => {
  const write = vi.fn().mockRejectedValueOnce(new Error('Connection dropped'))
  const { title, client, key } = setup(write)
  fireEvent.change(title, { target: { value: 'Revised' } })
  fireEvent.keyDown(title, { key: 'Enter' })
  await act(() => vi.advanceTimersByTimeAsync(5))
  expect(notify).toHaveBeenCalledTimes(1)
  act(() => title.focus())
  act(() => title.blur())
  await act(() => vi.advanceTimersByTimeAsync(5))
  expect(write.mock.calls).toEqual([[{ title: 'Revised' }], [{ title: 'Revised' }]])
  expect(client.getQueryData(key)).toMatchObject({ title: 'Revised' })
})
