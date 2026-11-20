import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { AnswerActions } from './AnswerActions'
import { askKeys } from './api'
import type { AskSource, AskTurn, ConversationDetail } from './api'

function turn(sources: Partial<AskSource>[] = []): AskTurn {
  return {
    id: 't1',
    conversation_id: 'c1',
    question: 'What blocks the release?',
    answer: 'Two issues [1].',
    outcome: 'answered',
    sources: sources as AskSource[],
    proposals: [],
  } as unknown as AskTurn
}

const proposal = { id: 'pr1', conversation_id: 'c1', turn_id: 't1', status: 'pending' }

function stubFetch() {
  const send = vi.fn<typeof fetch>().mockImplementation((input) => {
    const url = (input as Request).url
    const body = url.includes('/databases')
      ? [{ id: 'db1', title: 'Launch tasks', icon: null, level_rank: 10, project_id: 'p1' }]
      : proposal
    return Promise.resolve(
      new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } }),
    )
  })
  vi.stubGlobal('fetch', send)
  return send
}

async function sent(send: ReturnType<typeof stubFetch>) {
  await waitFor(() =>
    expect(send.mock.calls.some(([input]) => (input as Request).url.includes('/actions'))).toBe(
      true,
    ),
  )
  const [input] = send.mock.calls.find(([request]) =>
    (request as Request).url.includes('/actions'),
  )!
  const request = input as Request
  return { url: request.url, body: (await request.json()) as Record<string, unknown> }
}

function renderActions(value: AskTurn, projectId: string | undefined = 'p1') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData<ConversationDetail>(askKeys.conversation('c1'), {
    id: 'c1',
    title: 'Release',
    workspace_id: 'w1',
    project_id: 'p1',
    created_at: '',
    updated_at: '',
    turns: [value],
  })
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <AnswerActions turn={value} target={{ workspaceId: 'w1', projectId }} />
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return client
}

async function openMenu() {
  const user = userEvent.setup()
  screen.getByRole('button', { name: 'Save as a page, task or fact' }).focus()
  await user.keyboard('{Enter}')
  return user
}

describe('AnswerActions', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('proposes to save the answer as a page of the conversation project', async () => {
    const send = stubFetch()
    const client = renderActions(turn())
    const user = await openMenu()
    await user.click(screen.getByRole('menuitem', { name: 'Save as page' }))
    const { url, body } = await sent(send)
    expect(url).toContain('/ask/conversations/c1/turns/t1/actions')
    expect(body).toEqual({ action: 'save_page', project_id: 'p1' })
    // The proposal joins its turn, where its card is shown.
    await waitFor(() =>
      expect(
        client.getQueryData<ConversationDetail>(askKeys.conversation('c1'))?.turns[0]?.proposals,
      ).toEqual([proposal]),
    )
  })

  it('creates a task in the database the person picks', async () => {
    const send = stubFetch()
    renderActions(turn())
    const user = await openMenu()
    // From the keyboard: down to the item, right into the databases, Enter on one.
    await screen.findByRole('menuitem', { name: 'Create a task' })
    await user.keyboard('{ArrowDown}{ArrowRight}')
    const database = await screen.findByRole('menuitem', { name: 'Launch tasks' })
    await waitFor(() => expect(database).toHaveFocus())
    await user.keyboard('{Enter}')
    expect((await sent(send)).body).toEqual({ action: 'create_task', database_id: 'db1' })
  })

  it('adds a fact with the memory items it cites as evidence', async () => {
    const send = stubFetch()
    renderActions(turn([{ state: 'available', item_id: 'i1', kind: 'source' }]))
    const user = await openMenu()
    await user.click(screen.getByRole('menuitem', { name: 'Add as a fact' }))
    expect((await sent(send)).body).toEqual({ action: 'add_fact' })
  })

  it('adds a fact to the project when it cites no memory item', async () => {
    const send = stubFetch()
    renderActions(turn([{ state: 'available', item_id: 'f1', kind: 'fact' }]))
    const user = await openMenu()
    await user.click(screen.getByRole('menuitem', { name: 'Add as a fact' }))
    expect((await sent(send)).body).toEqual({ action: 'add_fact', project_id: 'p1' })
  })
})
