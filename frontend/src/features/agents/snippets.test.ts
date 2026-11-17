import { describe, expect, it } from 'vitest'
import { TOKEN_PLACEHOLDER, headerFor, snippetFor } from './snippets'

const url = 'https://syna.example.com/mcp'

describe('snippetFor', () => {
  it('builds the Claude Code command with the address of the instance', () => {
    expect(snippetFor('claude-code', url, 'syna_pat_abc')).toBe(
      'claude mcp add --transport http syna https://syna.example.com/mcp --header "Authorization: Bearer syna_pat_abc"',
    )
  })

  it('puts a clear placeholder where the token belongs when the person has none in hand', () => {
    for (const client of ['claude-code', 'claude-desktop', 'cursor', 'other'] as const) {
      const code = snippetFor(client, url)
      expect(code).toContain(TOKEN_PLACEHOLDER)
      expect(code).toContain(url)
      expect(code).not.toContain('syna_pat_')
    }
  })

  it('writes valid JSON for the clients that read a file', () => {
    for (const client of ['claude-desktop', 'cursor', 'other'] as const) {
      expect(() => JSON.parse(snippetFor(client, url, 'syna_pat_abc'))).not.toThrow()
    }
    expect(JSON.parse(snippetFor('cursor', url, 'syna_pat_abc'))).toEqual({
      mcpServers: {
        syna: { url, headers: { Authorization: 'Bearer syna_pat_abc' } },
      },
    })
  })

  it('keeps the token out of the arguments for Claude Desktop', () => {
    const config = JSON.parse(snippetFor('claude-desktop', url, 'syna_pat_abc'))
    expect(JSON.stringify(config.mcpServers.syna.args)).not.toContain('syna_pat_abc')
    expect(config.mcpServers.syna.env.SYNA_AUTHORIZATION).toBe('Bearer syna_pat_abc')
  })

  it('allows plain http for Claude Desktop only away from this machine', () => {
    const args = (address: string) =>
      JSON.parse(snippetFor('claude-desktop', address)).mcpServers.syna.args
    expect(args('http://syna.lan:8000/mcp')).toContain('--allow-http')
    expect(args('http://localhost:5190/mcp')).not.toContain('--allow-http')
    expect(args(url)).not.toContain('--allow-http')
  })
})

describe('headerFor', () => {
  it('shows the header every request carries', () => {
    expect(headerFor('syna_pat_abc')).toBe('Authorization: Bearer syna_pat_abc')
    expect(headerFor()).toBe(`Authorization: Bearer ${TOKEN_PLACEHOLDER}`)
  })
})
