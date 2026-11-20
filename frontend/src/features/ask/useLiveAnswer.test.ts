import { describe, expect, it } from 'vitest'
import type { AskProposal, AskSource } from './api'
import { withProposal, withSources, withStart, withTool } from './useLiveAnswer'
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
