import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { AgentGuideSection } from './AgentGuideSection'
import type { GuideScope } from './AgentGuideSection'

// The page editor itself is covered by GuideEditor.test: here it hands over one change.
vi.mock('@/features/pages/editor/GuideEditor', () => ({
  default: ({
    editable,
    onChange,
  }: {
    editable: boolean
    onChange?: (content: Record<string, unknown>) => void
  }) => (
    <button
      type="button"
      disabled={!editable}
      onClick={() => onChange?.({ type: 'doc', content: [] })}
    >
      editor
    </button>
  ),
}))

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const EMPTY = { markdown: '', content: { type: 'doc', content: [] }, max_length: 8000 }
const PROJECT: GuideScope = { kind: 'project', projectId: 'p1' }

function show(scope: GuideScope, editable: boolean) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentGuideSection scope={scope} editable={editable} />
    </QueryClientProvider>,
  )
}

describe('AgentGuideSection', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('saves the guide of a project once it changed', async () => {
    const send = vi.fn<typeof fetch>()
    send.mockResolvedValueOnce(json(EMPTY))
    send.mockResolvedValueOnce(json({ ...EMPTY, markdown: 'Recipes live in Kitchen.' }))
    vi.stubGlobal('fetch', send)
    show(PROJECT, true)

    expect(await screen.findByRole('heading', { name: 'Agent guide' })).toBeInTheDocument()
    const save = await screen.findByRole('button', { name: 'Save guide' })
    expect(save).toBeDisabled()
    fireEvent.click(await screen.findByRole('button', { name: 'editor' }))
    expect(save).toBeEnabled()
    fireEvent.click(save)

    await waitFor(() => expect(send).toHaveBeenCalledTimes(2))
    const request = send.mock.calls[1]![0] as Request
    expect(request.method).toBe('PUT')
    expect(request.url).toContain('/api/v1/projects/p1/agent-guide')
    expect(JSON.parse(await request.text())).toEqual({ content: { type: 'doc', content: [] } })
    await waitFor(() => expect(save).toBeDisabled())
  })

  it('tells a reader when there is no guide, without an editor', async () => {
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValue(json(EMPTY)))
    show(PROJECT, false)
    expect(await screen.findByText('No guide yet.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save guide' })).toBeNull()
  })

  it('lets a member read the guide of the server, and an admin go and change it', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn<typeof fetch>().mockResolvedValue(json({ ...EMPTY, markdown: 'Hello' })),
    )
    render(
      <MemoryRouter>
        <QueryClientProvider client={new QueryClient()}>
          <AgentGuideSection
            scope={{ kind: 'instance' }}
            editable={false}
            editTo="/settings/server/agents"
          />
        </QueryClientProvider>
      </MemoryRouter>,
    )
    expect(await screen.findByRole('button', { name: 'editor' })).toBeDisabled()
    expect(screen.getByRole('link', { name: 'Edit' })).toHaveAttribute(
      'href',
      '/settings/server/agents',
    )
    expect(screen.queryByRole('button', { name: 'Save guide' })).toBeNull()
  })

  it('reads the guide of the server from the instance', async () => {
    const send = vi.fn<typeof fetch>().mockResolvedValue(json({ ...EMPTY, markdown: 'Hello' }))
    vi.stubGlobal('fetch', send)
    show({ kind: 'instance' }, false)
    expect(await screen.findByRole('button', { name: 'editor' })).toBeDisabled()
    expect((send.mock.calls[0]![0] as Request).url).toContain('/api/v1/instance/agent-guide')
  })
})
