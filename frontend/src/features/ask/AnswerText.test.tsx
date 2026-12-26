import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { AnswerText } from './AnswerText'
import type { AskSource } from './api'

vi.mock('./sourceLinks', async (original) => ({
  ...(await original<typeof import('./sourceLinks')>()),
  useSourceTargets: () => ({
    target: () => ({ kind: 'panel', itemId: 'release' }),
    place: () => 'Atlas',
    isPersonal: () => false,
  }),
}))

const release: AskSource = {
  state: 'available',
  number: 1,
  title: 'Release process',
  excerpt: 'The release manager tags the build.',
  kind: 'source',
  item_id: 'release',
  chunk_id: null,
  conversation_id: null,
  level_rank: null,
  occurred_at: '2026-05-12T12:00:00Z',
  dated_at: '2026-06-03T12:00:00Z',
  changed_since: false,
  from_scan: false,
  origin: null,
  page_id: null,
  project_id: 'atlas',
  source_type: 'manual',
  url: null,
  verification_state: null,
  verified: null,
  whiteboard_id: null,
  workspace_id: 'workspace',
  derived_from: [],
  needs_redo: false,
  possibly_stale: false,
}

const citation = () => screen.getByRole('button', { name: 'Source 1: Release process' })
const preview = () => screen.getByRole('dialog', { name: 'Source 1: Release process' })

describe('AnswerText', () => {
  it('opens the preview on click and opens the full source through its action', async () => {
    const user = userEvent.setup()
    const openPanel = vi.fn()
    const onActive = vi.fn()
    render(
      <AnswerText
        text="Releases ship every second Tuesday [1]. Hotfixes any day [2]."
        sources={new Map([[1, release]])}
        active={null}
        onActive={onActive}
        onOpen={openPanel}
      />,
    )
    const chip = citation()
    expect(chip).toHaveAttribute('aria-expanded', 'false')
    await user.click(chip)
    expect(onActive).toHaveBeenCalledWith(1)
    const card = within(preview())
    expect(chip).toHaveAttribute('aria-expanded', 'true')
    expect(chip).toHaveAttribute('aria-controls', preview().id)
    expect(card.getByText(release.title!)).toBeVisible()
    expect(card.getByText(release.excerpt!)).toBeVisible()
    expect(card.getByText('Atlas')).toBeVisible()
    expect(openPanel).not.toHaveBeenCalled()
    await user.click(card.getByRole('button', { name: 'Open' }))
    expect(openPanel).toHaveBeenCalledWith(release)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Source 2' })).toBeInTheDocument()
  })

  it('says in the preview that a flagged summary may be outdated, with its sources', async () => {
    const user = userEvent.setup()
    const openPanel = vi.fn()
    const digest: AskSource = {
      ...release,
      kind: 'page',
      verification_state: 'unverified',
      needs_redo: true,
      derived_from: [
        {
          item_id: 'census',
          kind: 'source',
          workspace_id: 'workspace',
          project_id: 'atlas',
          title: 'Release calendar',
          source_type: 'manual',
          item_type: 'note',
          url: null,
          page_id: null,
          whiteboard_id: null,
        },
      ],
    }
    render(
      <AnswerText
        text="Releases ship every second Tuesday [1]."
        sources={new Map([[1, digest]])}
        active={null}
        onActive={vi.fn()}
        onOpen={openPanel}
      />,
    )
    await user.click(citation())
    const card = within(preview())
    expect(card.getByText('Unverified, may be outdated')).toBeVisible()
    expect(card.getByText('Derived from')).toBeVisible()
    await user.click(card.getByRole('button', { name: 'Release calendar' }))
    expect(openPanel).toHaveBeenCalledWith(
      expect.objectContaining({ item_id: 'census', title: 'Release calendar' }),
    )
  })

  it.each(['{Enter}', ' '])('opens with %j and returns focus on Escape', async (key) => {
    const user = userEvent.setup()
    view('Releases ship every second Tuesday [1].')
    await user.tab()
    expect(citation()).toHaveFocus()
    await user.keyboard(key)
    expect(preview()).toBeVisible()
    expect(within(preview()).getByRole('button', { name: 'Open' })).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(citation()).toHaveFocus())
  })

  it('dismisses the preview on an outside click', async () => {
    const user = userEvent.setup()
    view('Releases ship every second Tuesday [1].')
    await user.click(citation())
    expect(preview()).toBeVisible()
    await user.click(screen.getByText(/Releases ship every second Tuesday/))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(citation()).toHaveFocus())
  })

  it('keeps a chip in place when the highlighted citation changes, so a click still lands', () => {
    const props = {
      text: 'Releases ship every second Tuesday [1].',
      onActive: vi.fn(),
      onOpen: vi.fn(),
    }
    const { rerender } = render(
      <AnswerText {...props} sources={new Map([[1, release]])} active={null} />,
    )
    const chip = citation()
    fireEvent.mouseEnter(chip)
    expect(props.onActive).toHaveBeenCalledWith(1)
    rerender(<AnswerText {...props} sources={new Map([[1, release]])} active={1} />)
    expect(citation()).toBe(chip)
    expect(chip).toHaveAttribute('data-active', 'true')
  })

  const view = (text: string, writing = false) =>
    render(
      <AnswerText
        text={text}
        sources={new Map([[1, release]])}
        active={null}
        onActive={vi.fn()}
        onOpen={vi.fn()}
        writing={writing}
      />,
    )

  it('renders Markdown with citations inside lists and tables', () => {
    view(
      '## Plan\n\n**Ship** on `Tuesday` [1]\n\n- one [1]\n- two\n\n| a | b |\n|---|---|\n| x | y [1] |',
    )
    expect(screen.getByRole('heading', { name: 'Plan' })).toBeInTheDocument()
    expect(screen.getByText('Ship').tagName).toBe('STRONG')
    expect(screen.getByText('Tuesday').tagName).toBe('CODE')
    expect(screen.getAllByRole('listitem')).toHaveLength(2)
    const chips = screen.getAllByRole('button', { name: 'Source 1: Release process' })
    expect(chips).toHaveLength(3)
    expect(screen.getByRole('cell', { name: /y/ })).toContainElement(chips[2]!)
  })

  it('never renders HTML, images or links', () => {
    const { container } = view(
      'See [the docs](https://evil.example) ![pic](https://evil.example/p.png) <b>raw</b> <script>x</script>',
    )
    expect(container.querySelector('a, img, b, script')).toBeNull()
    expect(container).toHaveTextContent('See the docs')
  })

  it('waits for the rest of a table while it is written', () => {
    const { container } = view('Intro\n\n| a | b |', true)
    expect(container).toHaveTextContent('Intro')
    expect(container).not.toHaveTextContent('|')
  })
})
