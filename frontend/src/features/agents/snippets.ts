export const TOKEN_PLACEHOLDER = 'YOUR_SYNA_TOKEN'

export const CLIENTS = ['claude-code', 'claude-desktop', 'cursor', 'other'] as const
export type ClientId = (typeof CLIENTS)[number]

const LOOPBACK = new Set(['localhost', '127.0.0.1', '[::1]', '::1'])

/** Plain http to a host that is not this machine: mcp-remote refuses it unless told it is trusted. */
function needsAllowHttp(url: string): boolean {
  try {
    const { protocol, hostname } = new URL(url)
    return protocol === 'http:' && !LOOPBACK.has(hostname)
  } catch {
    return false
  }
}

function json(value: unknown): string {
  return JSON.stringify(value, null, 2)
}

/**
 * The exact command or configuration that connects a client to this instance. The token goes in
 * only when the person has just created it: otherwise a placeholder says where theirs belongs.
 */
export function snippetFor(client: ClientId, url: string, token?: string): string {
  const secret = token ?? TOKEN_PLACEHOLDER
  switch (client) {
    case 'claude-code':
      return `claude mcp add --transport http syna ${url} --header "Authorization: Bearer ${secret}"`
    case 'claude-desktop':
      // Claude Desktop starts local programs: mcp-remote bridges them to a server with a header.
      return json({
        mcpServers: {
          syna: {
            command: 'npx',
            args: [
              '-y',
              'mcp-remote',
              url,
              ...(needsAllowHttp(url) ? ['--allow-http'] : []),
              '--header',
              'Authorization:${SYNA_AUTHORIZATION}',
            ],
            env: { SYNA_AUTHORIZATION: `Bearer ${secret}` },
          },
        },
      })
    case 'cursor':
      return json({
        mcpServers: { syna: { url, headers: { Authorization: `Bearer ${secret}` } } },
      })
    case 'other':
      return json({
        mcpServers: { syna: { type: 'http', url, headers: { Authorization: `Bearer ${secret}` } } },
      })
  }
}

export function headerFor(token?: string): string {
  return `Authorization: Bearer ${token ?? TOKEN_PLACEHOLDER}`
}
