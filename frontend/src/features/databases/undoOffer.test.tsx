import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, renderHook, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import type { Database, Property, Row } from './model/types'
import { clearOffer, OFFER_MS, offerTime, offerUndo, settleOffer, takeOffer } from './undoOffer'

// The API client keeps the fetch it was made with: replace it before anything is imported.
const fetchMock = vi.hoisted(() => {
  const mock = vi.fn<(input: Request) => Promise<Response>>()
  globalThis.fetch = mock as unknown as typeof fetch
  return mock
})
import { useDatabaseActions } from './useDatabaseActions'

beforeAll(async () => {
  await i18n.changeLanguage('en')
})

afterEach(() => {
  clearOffer()
  vi.useRealTimers()
  fetchMock.mockReset()
})

describe('the offer of the last undo', () => {
  it('takes the action back once and dismisses its toast', () => {
    const restore = vi.fn()
    const dismiss = vi.fn()
    offerUndo('db', restore, dismiss)
    expect(takeOffer('db')).toBe(true)
    expect(restore).toHaveBeenCalledTimes(1)
    expect(dismiss).toHaveBeenCalledTimes(1)
    expect(takeOffer('db')).toBe(false)
  })

  it('belongs to one database and to the latest action', () => {
    const first = vi.fn()
    const second = vi.fn()
    offerUndo('db', first, vi.fn())
    offerUndo('db', second, vi.fn())
    expect(takeOffer('other')).toBe(false)
    expect(offerTime('other')).toBeNull()
    takeOffer('db')
    expect(first).not.toHaveBeenCalled()
    expect(second).toHaveBeenCalledTimes(1)
  })

  it('is gone once the toast button was used or the toast is over', () => {
    vi.useFakeTimers()
    const used = vi.fn()
    offerUndo('db', used, vi.fn())
    settleOffer(used)
    expect(takeOffer('db')).toBe(false)

    offerUndo('db', vi.fn(), vi.fn())
    vi.advanceTimersByTime(OFFER_MS + 1)
    expect(offerTime('db')).toBeNull()
  })
})

const property = (id: string, name: string) =>
  ({ id, name, type: 'text', position: 1, config: {} }) as unknown as Property
const row = (id: string, title: string) => ({ id, title, values: {} }) as unknown as Row
const database = (properties: Property[]) =>
  ({ id: 'db', properties, views: [] }) as unknown as Database

function answer(body: unknown, status = 200) {
  return status === 204
    ? new Response(null, { status })
    : new Response(JSON.stringify(body), {
        status,
        headers: { 'content-type': 'application/json' },
      })
}

function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const current = database([property('p1', 'Notes')])
  client.setQueryData(['databases', 'db'], current)
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>
      <Toaster>{children}</Toaster>
    </QueryClientProvider>
  )
  return renderHook(() => useDatabaseActions(current), { wrapper })
}

describe('Cmd/Ctrl+Z after an action with an Undo toast', () => {
  it('restores the trashed rows through the same call as the toast button', async () => {
    const calls: string[] = []
    fetchMock.mockImplementation(async (request) => {
      calls.push(`${request.method} ${new URL(request.url).pathname}`)
      return answer({})
    })
    const { result } = setup()
    await act(async () => {
      await result.current.trashRows([row('a', 'One'), row('b', 'Two')])
    })
    expect(calls).toEqual(['POST /api/v1/databases/db/rows/bulk-trash'])
    expect(offerTime('db')).not.toBeNull()

    await act(async () => {
      takeOffer('db')
    })
    await vi.waitFor(() => expect(calls).toContain('POST /api/v1/databases/db/rows/bulk-restore'))
  })

  it('restores a deleted property', async () => {
    const calls: string[] = []
    fetchMock.mockImplementation(async (request) => {
      calls.push(`${request.method} ${new URL(request.url).pathname}`)
      if (request.method === 'DELETE') return answer(null, 204)
      return answer(property('p1', 'Notes'))
    })
    const { result } = setup()
    await act(async () => {
      await result.current.deleteProperty(property('p1', 'Notes'))
    })
    await act(async () => {
      takeOffer('db')
    })
    await vi.waitFor(() =>
      expect(calls).toContain('POST /api/v1/databases/db/properties/p1/restore'),
    )
  })

  it('dismisses the toast with its Undo button', async () => {
    fetchMock.mockImplementation(async () => answer({}))
    function Probe() {
      const actions = useDatabaseActions(database([]))
      return <button onClick={() => void actions.trashRows([row('a', 'One')])}>trash</button>
    }
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Toaster>
          <Probe />
        </Toaster>
      </QueryClientProvider>,
    )
    await act(async () => {
      screen.getByText('trash').click()
    })
    expect(await screen.findByRole('button', { name: 'Undo' })).toBeInTheDocument()
    await act(async () => {
      takeOffer('db')
    })
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull()
  })
})
