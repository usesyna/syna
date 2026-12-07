import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { withParagraphs } from './AgentGuideParts'
import { AgentGuideSection } from './AgentGuideSection'
import type { GuideScope } from './AgentGuideSection'

// The page editor itself is covered by GuideEditor.test: here it shows which text it holds
// (the `label` of its content) and hands over one change.
vi.mock('@/features/pages/editor/GuideEditor', () => ({
  default: ({
    content,
    editable,
    onChange,
  }: {
    content: Record<string, unknown> | null
    editable: boolean
    onChange?: (content: Record<string, unknown>) => void
  }) => (
    <button
      type="button"
      disabled={!editable}
      onClick={() => onChange?.({ type: 'doc', content: [] })}
    >
      {typeof content?.label === 'string' ? content.label : 'editor'}
    </button>
  ),
}))

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const EMPTY = {
  markdown: '',
  content: { type: 'doc', content: [] },
  max_length: 8000,
  edited_at: null,
  edited_by: null,
}
const BASE = {
  markdown: '# Working with Syna',
  content: { type: 'doc', label: 'base' },
  length: 19,
}
const PROJECT: GuideScope = { kind: 'project', projectId: 'p1' }

/** A server answering each guide request: `guides` by path, the base guide, and previews
 * that read a draft as `draft` and the outline as itself. */
function serve(guides: Record<string, unknown>, draft = 'Recipes live in Kitchen.') {
  const send = vi.fn<typeof fetch>().mockImplementation(async (input) => {
    const request = input as Request
    const { pathname } = new URL(request.url)
    if (pathname.endsWith('/agent-guide/base')) return json(BASE)
    if (pathname.endsWith('/agent-guide/preview')) {
      const body = (await request.clone().json()) as { markdown?: string }
      const markdown = body.markdown ?? draft
      return json({
        markdown,
        content: { type: 'doc', label: 'outline' },
        length: [...markdown].length,
      })
    }
    if (request.method === 'PUT') return json({ ...EMPTY, markdown: draft })
    return json(guides[pathname] ?? EMPTY)
  })
  vi.stubGlobal('fetch', send)
  return send
}

function sent(send: ReturnType<typeof serve>, method: string, path: string) {
  return send.mock.calls
    .map(([input]) => input as Request)
    .filter((request) => request.method === method && request.url.endsWith(path))
}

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
    const send = serve({})
    show(PROJECT, true)

    expect(await screen.findByRole('heading', { name: 'Agent guide' })).toBeInTheDocument()
    const save = await screen.findByRole('button', { name: 'Save guide' })
    expect(save).toBeDisabled()
    expect(screen.getByText('Saved')).toBeInTheDocument()
    fireEvent.click(await screen.findByRole('button', { name: 'editor' }))
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument()
    // Saved only once the draft is counted, so that a guide too long is never sent.
    expect(save).toBeDisabled()
    expect(screen.getAllByText('Counting characters…')).not.toHaveLength(0)
    await waitFor(() => expect(save).toBeEnabled())
    fireEvent.click(save)

    await waitFor(() =>
      expect(sent(send, 'PUT', '/api/v1/projects/p1/agent-guide')).toHaveLength(1),
    )
    const request = sent(send, 'PUT', '/api/v1/projects/p1/agent-guide')[0]!
    expect(JSON.parse(await request.text())).toEqual({ content: { type: 'doc', content: [] } })
    await waitFor(() => expect(save).toBeDisabled())
    expect(screen.getByText('Saved')).toBeInTheDocument()
  })

  it('tells a reader when there is no guide, without an editor', async () => {
    serve({})
    show(PROJECT, false)
    expect(await screen.findByText('No guide yet.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save guide' })).toBeNull()
    expect(screen.queryByText('What to cover')).toBeNull()
  })

  it('shows a reader what an agent receives, from the saved guides', async () => {
    serve({
      '/api/v1/instance/agent-guide': { ...EMPTY, markdown: 'Server rules.' },
      '/api/v1/projects/p1/agent-guide': { ...EMPTY, markdown: 'Pantry holds the list.' },
    })
    show(PROJECT, false)
    const preview = (await screen.findByText('What an agent receives')).closest('details')!
    const parts = await within(preview).findAllByRole('listitem')
    await waitFor(() =>
      expect(parts.map((part) => part.querySelector('pre')?.textContent)).toEqual([
        '# Working with Syna',
        'Server rules.',
        'Pantry holds the list.',
      ]),
    )
    // The base guide is English, whatever the language of the interface.
    expect(parts[0]!.querySelector('pre')).toHaveAttribute('lang', 'en')
    expect(within(preview).getByText('54 characters')).toBeInTheDocument()
  })

  it('totals what an agent receives only once every part is there', async () => {
    const send = serve({ '/api/v1/projects/p1/agent-guide': { ...EMPTY, markdown: 'Hi' } })
    const answer = send.getMockImplementation()!
    let failing = true
    send.mockImplementation(async (input) => {
      const request = input as Request
      if (failing && request.url.endsWith('/api/v1/instance/agent-guide')) {
        return json({ detail: 'Down', code: 'server.error', params: {} }, 500)
      }
      return answer(input)
    })
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <AgentGuideSection scope={PROJECT} editable />
      </QueryClientProvider>,
    )
    const preview = (await screen.findByText('What an agent receives')).closest('details')!
    const retry = await within(preview).findByRole('button', { name: /try again|retry/i })
    expect(within(preview).getByText('Counting characters…')).toBeInTheDocument()
    failing = false
    fireEvent.click(retry)
    // 19 + 0 + 2.
    expect(await within(preview).findByText('21 characters')).toBeInTheDocument()
  })

  it('lets a member read the guide of the server, and an admin go and change it', async () => {
    serve({ '/api/v1/instance/agent-guide': { ...EMPTY, markdown: 'Hello' } })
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
    const send = serve({ '/api/v1/instance/agent-guide': { ...EMPTY, markdown: 'Hello' } })
    show({ kind: 'instance' }, false)
    expect(await screen.findByRole('button', { name: 'editor' })).toBeDisabled()
    expect(sent(send, 'GET', '/api/v1/instance/agent-guide')).toHaveLength(1)
  })

  it('shows the base guide of Syna read-only before the guide of the server', async () => {
    serve({ '/api/v1/instance/agent-guide': { ...EMPTY, markdown: 'Hello' } })
    show({ kind: 'instance' }, true)
    const base = (await screen.findByText('Syna base guide')).closest('details')!
    expect(base).not.toHaveAttribute('open')
    expect(within(base).getByText('Read-only')).toBeInTheDocument()
    expect(await within(base).findByText('19 characters')).toBeInTheDocument()
    expect(await within(base).findByRole('button', { name: 'base' })).toBeDisabled()
    // Before the server's own guide, which stays editable.
    const own = screen.getByRole('button', { name: 'editor' })
    expect(base.compareDocumentPosition(own) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(own).toBeEnabled()
  })

  it('counts the characters of a draft as agents would read it', async () => {
    const send = serve(
      { '/api/v1/projects/p1/agent-guide': { ...EMPTY, markdown: 'Hi' } },
      'é'.repeat(8001),
    )
    show(PROJECT, true)
    expect(await screen.findByText('2 of 8,000 characters')).toBeInTheDocument()
    fireEvent.click(await screen.findByRole('button', { name: 'editor' }))
    expect(await screen.findByText(/8,001 of 8,000 characters/)).toBeInTheDocument()
    expect(screen.getByText(/Shorten it to save/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save guide' })).toBeDisabled()
    const [preview] = sent(send, 'POST', '/api/v1/instance/agent-guide/preview')
    expect(JSON.parse(await preview!.text())).toEqual({ content: { type: 'doc', content: [] } })

    // Discarding the draft brings back the saved guide and its count.
    fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }))
    expect(await screen.findByText('2 of 8,000 characters')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save guide' })).toBeDisabled()
  })

  it('says when a draft could not be counted, and counts it again', async () => {
    const send = serve({})
    const answer = send.getMockImplementation()!
    let failing = true
    send.mockImplementation(async (input) => {
      const request = input as Request
      if (failing && request.url.endsWith('/agent-guide/preview')) {
        return json({ detail: 'Down', code: 'server.error', params: {} }, 500)
      }
      return answer(input)
    })
    show(PROJECT, true)
    fireEvent.click(await screen.findByRole('button', { name: 'editor' }))
    expect(await screen.findByText('The characters could not be counted.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save guide' })).toBeDisabled()
    failing = false
    fireEvent.click(screen.getByRole('button', { name: 'Count again' }))
    expect(await screen.findByText('24 of 8,000 characters')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save guide' })).toBeEnabled()
  })

  it('asks to shorten a draft too long to count, without counting it again', async () => {
    const send = serve({})
    const answer = send.getMockImplementation()!
    let length: number | undefined = 40123
    send.mockImplementation(async (input) => {
      const request = input as Request
      if (request.url.endsWith('/agent-guide/preview')) {
        const params = length === undefined ? { max_length: 8000 } : { max_length: 8000, length }
        return json({ detail: 'Too long', code: 'agent_guide.too_long', params }, 422)
      }
      return answer(input)
    })
    show(PROJECT, true)
    fireEvent.click(await screen.findByRole('button', { name: 'editor' }))
    expect(await screen.findByText(/40,123 of 8,000 characters/)).toBeInTheDocument()
    expect(screen.getByText(/Shorten it to save/)).toBeInTheDocument()
    expect(screen.getByText('Too long to show: shorten the guide to save it.')).toBeInTheDocument()
    expect(screen.queryByText('The characters could not be counted.')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Count again' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save guide' })).toBeDisabled()

    // Without the length, it says the draft is over the limit.
    length = undefined
    fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }))
    fireEvent.click(await screen.findByRole('button', { name: 'editor' }))
    expect(await screen.findByText(/More than 8,000 characters/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save guide' })).toBeDisabled()
  })

  it('keeps the editor still while the outline comes', async () => {
    const send = serve({})
    const answer = send.getMockImplementation()!
    let release: () => void = () => undefined
    const held = new Promise<void>((resolve) => (release = resolve))
    send.mockImplementation(async (input) => {
      const request = input as Request
      if (request.url.endsWith('/agent-guide/preview')) await held
      return answer(input)
    })
    show({ kind: 'instance' }, true)
    fireEvent.click(await screen.findByRole('button', { name: 'Start from this outline' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'editor' })).toBeDisabled())
    release()
    expect(await screen.findByRole('button', { name: 'outline' })).toBeEnabled()
  })

  it('starts an empty guide from an outline that is saved only when the person saves', async () => {
    const send = serve({})
    show({ kind: 'instance' }, true)
    const outline = (await screen.findByText('What to cover')).closest('details')!
    expect(outline).toHaveAttribute('open')
    for (const section of [
      'Where things live',
      'Naming conventions',
      'What not to touch',
      'Whom to ask',
    ]) {
      expect(within(outline).getByText(section)).toBeInTheDocument()
    }
    fireEvent.click(within(outline).getByRole('button', { name: 'Start from this outline' }))

    expect(await screen.findByRole('button', { name: 'outline' })).toBeEnabled()
    const [preview] = sent(send, 'POST', '/api/v1/instance/agent-guide/preview')
    expect(JSON.parse(await preview!.text())).toEqual({
      markdown:
        '### Where things live\n\n### Naming conventions\n\n### What not to touch\n\n### Whom to ask',
    })
    expect(sent(send, 'PUT', '/api/v1/instance/agent-guide')).toHaveLength(0)
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument()
    expect(within(outline).queryByRole('button', { name: 'Start from this outline' })).toBeNull()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save guide' })).toBeEnabled())
  })

  it('tells who changed the guide last', async () => {
    serve({
      '/api/v1/projects/p1/agent-guide': {
        ...EMPTY,
        markdown: 'Hi',
        edited_at: '2026-12-07T10:00:00Z',
        edited_by: { user_id: 'u1', name: 'Olivia Owner' },
      },
    })
    show(PROJECT, true)
    expect(await screen.findByText(/Last changed by Olivia Owner/)).toBeInTheDocument()
  })

  it('previews what an agent receives in a project, in order', async () => {
    serve({
      '/api/v1/instance/agent-guide': { ...EMPTY, markdown: 'Server rules.' },
      '/api/v1/projects/p1/agent-guide': { ...EMPTY, markdown: 'Pantry holds the list.' },
    })
    show(PROJECT, true)
    const preview = (await screen.findByText('What an agent receives')).closest('details')!
    const parts = await within(preview).findAllByRole('listitem')
    expect(parts.map((part) => part.querySelector('pre')?.textContent)).toEqual([
      '# Working with Syna',
      'Server rules.',
      'Pantry holds the list.',
    ])
    expect(within(parts[0]!).getByText('Syna base guide')).toBeInTheDocument()
    expect(within(parts[2]!).getByText('22 characters')).toBeInTheDocument()
    // 19 + 13 + 22.
    expect(within(preview).getByText('54 characters')).toBeInTheDocument()
  })

  it('shows the base guide read-only on a project too', async () => {
    serve({})
    show(PROJECT, true)
    const base = (await screen.findAllByText('Syna base guide'))[0]!.closest('details')!
    expect(within(base).getByText('Read-only')).toBeInTheDocument()
    expect(base).not.toHaveAttribute('open')
  })

  it('shows whether the guide is saved next to its save button', async () => {
    serve({})
    show(PROJECT, true)
    const save = await screen.findByRole('button', { name: 'Save guide' })
    expect(within(save.parentElement!).getByRole('status')).toHaveTextContent('Saved')
  })
})

describe('withParagraphs', () => {
  it('puts an empty paragraph under each heading of the outline', () => {
    const heading = (id: string) => ({
      type: 'blockContainer',
      attrs: { id },
      content: [{ type: 'heading', attrs: { level: 3 }, content: [{ type: 'text', text: id }] }],
    })
    const doc = withParagraphs({
      type: 'doc',
      content: [{ type: 'blockGroup', content: [heading('a'), heading('b')] }],
    }) as {
      content: { content: { attrs: { id: string }; content: { type: string }[] }[] }[]
    }
    expect(doc.content[0]!.content.map((block) => block.content[0]!.type)).toEqual([
      'heading',
      'paragraph',
      'heading',
      'paragraph',
    ])
    // Ids of their own, from their headings: no secure context needed.
    expect(doc.content[0]!.content.map((block) => block.attrs.id)).toEqual([
      'a',
      'a-text',
      'b',
      'b-text',
    ])
  })
})
