export interface McpTool {
  name: string
  description: string
  /** True for a tool that changes something: only a read-write token is offered it. */
  writes: boolean
}

export type McpFailure = 'unauthorized' | 'disabled' | 'unreachable' | 'rate_limited' | 'invalid'

export class McpError extends Error {
  constructor(readonly failure: McpFailure) {
    super(`The agent server check failed: ${failure}`)
    this.name = 'McpError'
  }
}

interface ToolsResult {
  result?: {
    tools?: {
      name?: unknown
      description?: unknown
      annotations?: { readOnlyHint?: unknown }
    }[]
  }
}

/** A streamable HTTP server may answer with one JSON document or with an event stream. */
function parse(body: string, contentType: string): ToolsResult {
  if (!contentType.includes('text/event-stream')) return JSON.parse(body) as ToolsResult
  for (const line of body.split('\n')) {
    if (line.startsWith('data:')) return JSON.parse(line.slice(5)) as ToolsResult
  }
  throw new McpError('invalid')
}

/**
 * Asks the agent server which tools this token has. Needs the secret, so it only runs while the
 * person has it in hand; it calls no tool, so it leaves the token's call count untouched.
 */
export async function fetchTools(
  url: string,
  token: string,
  signal?: AbortSignal,
): Promise<McpTool[]> {
  let response: Response
  try {
    response = await fetch(url, {
      method: 'POST',
      signal,
      headers: {
        Authorization: `Bearer ${token}`,
        'Content-Type': 'application/json',
        Accept: 'application/json, text/event-stream',
      },
      body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list' }),
    })
  } catch {
    // The browser could not reach it, or the server does not allow this page to ask.
    throw new McpError('unreachable')
  }
  if (response.status === 401 || response.status === 403) throw new McpError('unauthorized')
  if (response.status === 404) throw new McpError('disabled')
  if (response.status === 429) throw new McpError('rate_limited')
  if (!response.ok) throw new McpError('unreachable')
  let tools: ToolsResult['result']
  try {
    tools = parse(await response.text(), response.headers.get('content-type') ?? '').result
  } catch {
    throw new McpError('invalid')
  }
  if (!tools?.tools) throw new McpError('invalid')
  return tools.tools.flatMap((tool) =>
    typeof tool.name === 'string'
      ? [
          {
            name: tool.name,
            description: typeof tool.description === 'string' ? tool.description : '',
            writes: tool.annotations?.readOnlyHint === false,
          },
        ]
      : [],
  )
}
