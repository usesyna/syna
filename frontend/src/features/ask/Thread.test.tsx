import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import type { AskSource, AskTurn } from './api'
import { Thread } from './Thread'
import type { TurnContext, TurnView } from './Turn'

vi.mock('@/api/hooks', async (original) => ({
  ...(await original<typeof import('@/api/hooks')>()),
  useLevels: () => ({ data: [] }),
}))

vi.mock('./sourceLinks', async (original) => ({
  ...(await original<typeof import('./sourceLinks')>()),
  useSourceTargets: () => ({
    target: () => ({ kind: 'panel', itemId: 'item' }),
    place: () => null,
    shareLink: () => null,
    isPersonal: () => false,
  }),
}))

function source(number: number): AskSource {
  return {
    state: 'available',
    number,
    title: `Source ${number} title`,
    level_rank: null,
    workspace_id: null,
    item_id: `item-${number}`,
    kind: 'page',
    excerpt: null,
    source_type: null,
    occurred_at: null,
    url: null,
  } as AskSource
}

function view(index: number): TurnView {
  const sources = [source(1), source(2)]
  const turn = {
    id: `turn-${index}`,
    conversation_id: 'c1',
    question: `Question ${index}`,
    answer: `Answer ${index} [1] [2].`,
    outcome: 'answered',
    withheld: false,
    stopped: false,
    sources,
    feedback: null,
    model: null,
    ceiling_limited: false,
    workspaces_left_out: false,
    disagreements: [],
    people: null,
    mode: 'answer',
  } as unknown as AskTurn
  return {
    key: `turn-${index}`,
    question: turn.question,
    query: null,
    phase: 'done',
    text: turn.answer ?? '',
    sources,
    mode: 'answer',
    turn,
  }
}

function renderThread(views = [view(1), view(2), view(3)]) {
  const context: TurnContext = {
    conversationId: 'c1',
    canWiden: true,
    isAdmin: false,
    seesHealth: false,
    logs: false,
    answerActions: null,
    onAskAgain: vi.fn(),
    onRephrase: vi.fn(),
    onWiden: vi.fn(),
    onOpenSource: vi.fn(),
  }
  const queryClient = new QueryClient()
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <TooltipProvider>
          <Thread views={views} context={context} />
          <textarea aria-label="Composer" />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return context
}

const answer = (index: number) => screen.getByRole('group', { name: `Answer ${index} of 3` })

describe('Thread keyboard', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })

  it('warns when all cited sources are expired or unverified', () => {
    const first = view(1)
    const second = view(2)
    first.turn!.sources = [
      { ...source(1), verification_state: 'expired' },
      { ...source(2), verification_state: 'unverified' },
    ]
    second.turn!.sources = [
      { ...source(1), verification_state: 'expired' },
      { ...source(2), verification_state: 'verified' },
    ]
    renderThread([first, second])

    expect(
      screen.getAllByText('This answer relies only on unverified or expired sources.'),
    ).toHaveLength(1)
  })

  it('lets Tab reach one answer, the newest until another is chosen', () => {
    renderThread()
    expect(answer(3)).toHaveAttribute('tabindex', '0')
    expect(answer(1)).toHaveAttribute('tabindex', '-1')
    fireEvent.keyDown(document.body, { key: 'k' })
    fireEvent.keyDown(document.body, { key: 'k' })
    expect(answer(2)).toHaveAttribute('tabindex', '0')
    expect(answer(3)).toHaveAttribute('tabindex', '-1')
  })

  it('moves between answers with J and K, from the newest and within the thread', () => {
    renderThread()
    fireEvent.keyDown(document.body, { key: 'j' })
    expect(answer(3)).toHaveFocus()
    fireEvent.keyDown(document.activeElement!, { key: 'k' })
    expect(answer(2)).toHaveFocus()
    fireEvent.keyDown(document.activeElement!, { key: 'K' })
    fireEvent.keyDown(document.activeElement!, { key: 'k' })
    expect(answer(1)).toHaveFocus()
    fireEvent.keyDown(document.activeElement!, { key: 'j' })
    expect(answer(2)).toHaveFocus()
  })

  it('opens a source of the answer the keyboard is on with its number', () => {
    const context = renderThread()
    fireEvent.keyDown(document.body, { key: 'k' })
    fireEvent.keyDown(document.activeElement!, { key: '2' })
    expect(context.onOpenSource).toHaveBeenCalledWith(view(3).sources![1])
    fireEvent.keyDown(document.activeElement!, { key: '7' })
    expect(context.onOpenSource).toHaveBeenCalledTimes(1)
  })

  it('copies the answer the keyboard is on with C', () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.assign(navigator, { clipboard: { writeText } })
    renderThread()
    fireEvent.keyDown(document.body, { key: 'j' })
    fireEvent.keyDown(document.activeElement!, { key: 'k' })
    fireEvent.keyDown(document.activeElement!, { key: 'c' })
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining('Answer 2'))
  })

  it('leaves keys typed in a field, or with a modifier, alone', () => {
    const context = renderThread()
    const composer = screen.getByRole('textbox', { name: 'Composer' })
    composer.focus()
    fireEvent.keyDown(composer, { key: 'j' })
    expect(composer).toHaveFocus()
    fireEvent.keyDown(document.body, { key: 'j', metaKey: true })
    expect(composer).toHaveFocus()
    answer(3).focus()
    fireEvent.keyDown(answer(3), { key: '1', ctrlKey: true })
    expect(context.onOpenSource).not.toHaveBeenCalled()
  })
})
