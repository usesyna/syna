import { describe, expect, it, vi } from 'vitest'
import { dispatchEvent, parseSse, StreamBroken } from './stream'

async function* from(chunks: string[]) {
  for (const chunk of chunks) yield chunk
}

async function collect(chunks: string[]) {
  const events = []
  for await (const event of parseSse(from(chunks))) events.push(event)
  return events
}

describe('parseSse', () => {
  it('reads events split across chunks', async () => {
    const events = await collect([
      'event: start\ndata: {"query":"q"',
      ',"sources":[]}\n\nevent: tok',
      'en\ndata: {"text":"Hi"}\n\n',
      'event: result\r\ndata: {}\r\n\r\n',
    ])
    expect(events).toEqual([
      { event: 'start', data: '{"query":"q","sources":[]}' },
      { event: 'token', data: '{"text":"Hi"}' },
      { event: 'result', data: '{}' },
    ])
  })

  it('keeps the last event without a trailing blank line', async () => {
    expect(await collect(['event: error\ndata: {"code":"ask.failed"}'])).toEqual([
      { event: 'error', data: '{"code":"ask.failed"}' },
    ])
  })
})

describe('dispatchEvent', () => {
  const handlers = () => ({
    onStart: vi.fn(),
    onToken: vi.fn(),
    onTool: vi.fn(),
    onSources: vi.fn(),
    onProposal: vi.fn(),
  })

  it('hands each event of agent mode to its handler', () => {
    const on = handlers()
    dispatchEvent({ event: 'start', data: '{"query":"q","sources":[],"mode":"agent"}' }, on)
    dispatchEvent(
      { event: 'tool', data: '{"name":"search","phase":"start","label":"Searching"}' },
      on,
    )
    dispatchEvent({ event: 'source', data: '{"sources":[{"state":"available","number":1}]}' }, on)
    dispatchEvent({ event: 'proposal', data: '{"id":"p1","status":"pending"}' }, on)
    dispatchEvent({ event: 'token', data: '{"text":"Hi"}' }, on)
    expect(on.onStart).toHaveBeenCalledWith({ query: 'q', sources: [], mode: 'agent' })
    expect(on.onTool).toHaveBeenCalledWith({ name: 'search', phase: 'start', label: 'Searching' })
    expect(on.onSources).toHaveBeenCalledWith([{ state: 'available', number: 1 }])
    expect(on.onProposal).toHaveBeenCalledWith({ id: 'p1', status: 'pending' })
    expect(on.onToken).toHaveBeenCalledWith('Hi')
  })

  it('returns the saved turn, and fails on an error event', () => {
    const on = handlers()
    expect(dispatchEvent({ event: 'result', data: '{"id":"t1"}' }, on)).toEqual({ id: 't1' })
    expect(dispatchEvent({ event: 'ping', data: '{}' }, on)).toBeUndefined()
    expect(() => dispatchEvent({ event: 'error', data: '{}' }, on)).toThrow(StreamBroken)
  })
})
