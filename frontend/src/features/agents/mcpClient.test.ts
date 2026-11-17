import { afterEach, describe, expect, it, vi } from 'vitest'
import { McpError, WRITE_TOOLS, fetchTools, firstSentence, isKnownTool } from './mcpClient'

function respond(status: number, body: string, contentType = 'application/json') {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(body, { status, headers: { 'Content-Type': contentType } })),
  )
}

afterEach(() => vi.unstubAllGlobals())

const listing = {
  jsonrpc: '2.0',
  id: 1,
  result: {
    tools: [
      { name: 'search', description: 'Search it. More.', annotations: { readOnlyHint: true } },
      { name: 'create_page', description: 'Create.', annotations: { readOnlyHint: false } },
    ],
  },
}

describe('fetchTools', () => {
  it('lists the tools of the server and which ones write', async () => {
    respond(200, JSON.stringify(listing))
    const tools = await fetchTools('https://syna.example.com/mcp', 'syna_pat_abc')
    expect(tools).toEqual([
      { name: 'search', description: 'Search it. More.', writes: false },
      { name: 'create_page', description: 'Create.', writes: true },
    ])
    const [, init] = vi.mocked(fetch).mock.calls[0]!
    expect((init!.headers as Record<string, string>).Authorization).toBe('Bearer syna_pat_abc')
    expect(JSON.parse(init!.body as string).method).toBe('tools/list')
  })

  it('reads an event stream answer', async () => {
    respond(200, `event: message\ndata: ${JSON.stringify(listing)}\n\n`, 'text/event-stream')
    expect(await fetchTools('u', 't')).toHaveLength(2)
  })

  it.each([
    [401, 'unauthorized'],
    [404, 'disabled'],
    [429, 'rate_limited'],
    [500, 'unreachable'],
  ])('names a %i answer', async (status, failure) => {
    respond(status, '{}')
    await expect(fetchTools('u', 't')).rejects.toMatchObject({ failure })
  })

  it('says unreachable when the browser cannot get through', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    await expect(fetchTools('u', 't')).rejects.toBeInstanceOf(McpError)
    await expect(fetchTools('u', 't')).rejects.toMatchObject({ failure: 'unreachable' })
  })

  it('refuses an answer that is not a tool list', async () => {
    respond(200, '{"result":{}}')
    await expect(fetchTools('u', 't')).rejects.toMatchObject({ failure: 'invalid' })
  })
})

describe('tool words', () => {
  it('cuts a description at its first sentence', () => {
    expect(firstSentence('Search the company. Best match first.')).toBe('Search the company.')
    expect(firstSentence('No full stop')).toBe('No full stop')
  })

  it('knows the tools it has words for, and which of them write', () => {
    expect(isKnownTool('search')).toBe(true)
    expect(isKnownTool('drop_database')).toBe(false)
    expect(WRITE_TOOLS.every(isKnownTool)).toBe(true)
  })
})
