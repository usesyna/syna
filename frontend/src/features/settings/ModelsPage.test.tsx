import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import i18n from '@/i18n'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import type { ShellPageValue } from '@/features/shell/WorkspaceContext'
import type { ModelSlot } from './api'
import { SlotCard } from './ModelsPage'

const workspace = { id: 'w1', slug: 'acme', role: 'owner', kind: 'company' } as Workspace

function slot(change: Partial<ModelSlot> = {}): ModelSlot {
  return {
    slot: 'chat',
    configured: true,
    has_workspace_key: true,
    model: 'qwen3',
    provider: 'openai_compatible',
    base_url: 'https://models.example.com/v1',
    source: 'workspace',
    tools: true,
    ...change,
  }
}

function renderCard(value: ModelSlot) {
  const send = vi
    .fn<typeof fetch>()
    .mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify([value]), { headers: { 'Content-Type': 'application/json' } }),
      ),
    )
  vi.stubGlobal('fetch', send)
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ShellPageContext.Provider value={{ workspace } as ShellPageValue}>
        <SlotCard slot={value} />
      </ShellPageContext.Provider>
    </QueryClientProvider>,
  )
  return send
}

async function sentBody(send: ReturnType<typeof renderCard>) {
  await waitFor(() => expect(send).toHaveBeenCalled())
  const request = send.mock.calls[0]![0] as Request
  return (await request.json()) as Record<string, unknown>
}

describe('SlotCard tool use', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('keeps tool use on when another field of the slot is saved', async () => {
    const send = renderCard(slot())
    const toggle = screen.getByRole('switch', { name: 'Tool use (agent mode)' })
    expect(toggle).toHaveAttribute('aria-checked', 'true')
    fireEvent.change(screen.getByRole('textbox', { name: 'Model' }), {
      target: { value: 'qwen3-32b' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await sentBody(send)).toMatchObject({ model: 'qwen3-32b', tools: true })
  })

  it('sends tool use off once it is turned off', async () => {
    const send = renderCard(slot())
    fireEvent.click(screen.getByRole('switch', { name: 'Tool use (agent mode)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await sentBody(send)).toMatchObject({ tools: false })
  })

  it('offers it only for an OpenAI-compatible chat model', () => {
    renderCard(slot({ provider: 'anthropic', base_url: null }))
    expect(screen.queryByRole('switch')).not.toBeInTheDocument()
  })
})
