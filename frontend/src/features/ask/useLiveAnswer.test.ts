import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import * as api from './api'
import type { AskProposal, AskSource, AskTurn, ConversationDetail } from './api'
import * as stream from './stream'
import { useLiveAnswer, withProposal, withSources, withStart, withTool } from './useLiveAnswer'
import type { LiveTurn } from './useLiveAnswer'

const turn: LiveTurn = {
  key: 'live-1',
  question: 'What blocks the release?',
  mode: 'answer',
  phase: 'searching',
  query: null,
  sources: null,
  text: '',
  steps: [],
  proposals: [],
}

const source = (number: number) => ({ state: 'available', number }) as AskSource
const proposal = (id: string, status: AskProposal['status'] = 'pending') =>
  ({ id, status }) as AskProposal

afterEach(() => vi.restoreAllMocks())

it('waits for a stopped first reply before allowing a follow-up in its conversation', async () => {
  const saved = { id: 't1', conversation_id: 'c1', stopped: true } as AskTurn
  const request = { question: turn.question, workspace_id: 'w1' }
  const onResult = vi.fn()
  const onRestore = vi.fn()
  const fetch = vi
    .spyOn(api, 'getConversation')
    .mockRejectedValueOnce(new ApiError(404))
    .mockResolvedValue({ turns: [saved] } as ConversationDetail)
  const ask = vi.spyOn(stream, 'askStream').mockImplementation((_request, handlers, signal) => {
    handlers.onStart({
      query: 'q',
      sources: [],
      mode: 'agent',
      conversation_id: 'c1',
      turn_id: 't1',
    })
    return new Promise((_resolve, reject) =>
      signal.addEventListener('abort', () => reject(signal.reason), { once: true }),
    )
  })
  const { result } = renderHook(() => useLiveAnswer({ onResult, onRestore }))
  act(() => void result.current.ask(request))
  act(() => result.current.stop())
  await waitFor(() => expect(result.current.live?.phase).toBe('stopped'))

  expect(result.current.busy).toBe(true)
  act(() => void result.current.ask({ question: 'Create the first page' }))
  expect(ask).toHaveBeenCalledTimes(1)

  await waitFor(() => expect(onResult).toHaveBeenCalledWith(saved, expect.anything(), request))
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(fetch).toHaveBeenLastCalledWith('c1', expect.any(AbortSignal))
  // The result is handed over in the same tick, but drawn after it.
  await waitFor(() => expect(result.current.live).toBeNull())
  expect(result.current.busy).toBe(false)
  expect(onRestore).not.toHaveBeenCalled()
})

describe('live agent turn', () => {
  it('keeps the steps, ending the one that runs', () => {
    let live = withStart(turn, { query: 'q', sources: [], mode: 'agent' })
    expect(live).toMatchObject({ phase: 'writing', mode: 'agent', sources: [] })
    live = withTool(live, { name: 'search', phase: 'start', label: 'Searching' })
    expect(live.steps).toEqual([{ tool: 'search', label: 'Searching', outcome: null }])
    live = withTool(live, { name: 'search', phase: 'end', label: 'Searching', outcome: 'ok' })
    live = withTool(live, { name: 'get_page', phase: 'start', label: 'Reading a page' })
    expect(live.steps).toEqual([
      { tool: 'search', label: 'Searching', outcome: 'ok' },
      { tool: 'get_page', label: 'Reading a page', outcome: null },
    ])
  })

  it('drops what was written before a tool: the answer starts after it', () => {
    const live = withTool(
      { ...turn, phase: 'writing', text: 'Let me look.' },
      { name: 'search', phase: 'start', label: 'Searching' },
    )
    expect(live.text).toBe('')
  })

  it('adds new sources once each', () => {
    let live = withSources({ ...turn, sources: [] }, [source(1), source(2)])
    live = withSources(live, [source(2), source(3)])
    expect(live.sources?.map((item) => item.number)).toEqual([1, 2, 3])
  })

  it('keeps every proposal, replacing one sent again', () => {
    let live = withProposal(turn, proposal('p1'))
    live = withProposal(live, proposal('p2'))
    live = withProposal(live, proposal('p1', 'discarded'))
    expect(live.proposals.map((item) => [item.id, item.status])).toEqual([
      ['p1', 'discarded'],
      ['p2', 'pending'],
    ])
  })

  it('starts again in answer mode when the model refused tools', () => {
    let live = withStart(turn, { query: 'q', sources: [], mode: 'agent' })
    live = withTool(live, { name: 'search', phase: 'start', label: 'Searching' })
    live = withStart(live, { query: 'q', sources: [source(1)], mode: 'answer' })
    expect(live).toMatchObject({ mode: 'answer', steps: [], sources: [source(1)] })
  })
})
