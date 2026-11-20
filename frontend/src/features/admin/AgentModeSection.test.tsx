import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { AgentModeSection } from './AgentModeSection'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const SETTINGS = { workspace_creation: 'everyone', mcp_enabled: true, ask_agent_mode: true }

describe('AgentModeSection', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('shows the instance setting and switches agent mode off', async () => {
    const send = vi.fn<typeof fetch>()
    send.mockResolvedValueOnce(json(SETTINGS))
    send.mockResolvedValueOnce(json({ ...SETTINGS, ask_agent_mode: false }))
    send.mockResolvedValue(json({}))
    vi.stubGlobal('fetch', send)
    render(
      <QueryClientProvider client={new QueryClient()}>
        <AgentModeSection />
      </QueryClientProvider>,
    )

    const toggle = await screen.findByRole('switch', { name: 'Agent mode in Ask Syna' })
    expect(toggle).toHaveAttribute('aria-checked', 'true')
    expect(toggle).toHaveAccessibleDescription(/every change it proposes waits/)
    fireEvent.click(toggle)

    await waitFor(() => expect(toggle).toHaveAttribute('aria-checked', 'false'))
    const request = send.mock.calls[1]![0] as Request
    expect(request.method).toBe('PATCH')
    expect(request.url).toContain('/api/v1/instance/settings')
    expect(JSON.parse(await request.text())).toEqual({ ask_agent_mode: false })
  })
})
