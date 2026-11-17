import { describe, expect, it } from 'vitest'
import { parseSse } from './stream'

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
