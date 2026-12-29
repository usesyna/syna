import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import i18n from '@/i18n'
import { ReferencesContext } from '@/features/pages/editor/references'
import type { ReferencesValue } from '@/features/pages/editor/references'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import type { ShellPageValue } from '@/features/shell/WorkspaceContext'
import { AssistantBody } from './AssistantBody'

vi.mock('../emoji/custom', () => ({
  useCustomEmoji: () => ({ list: [], byValue: new Map(), byId: new Map(), loading: false }),
  withCustomEmoji: (text: string) => text,
}))

const ITEM = '15d345bf-a60d-4dad-a60c-fb30f60fdef4'

function wrap(children: ReactNode, role: Workspace['role'] = 'editor') {
  const workspace = { id: 'w1', slug: 'acme', role, kind: 'company' } as Workspace
  const references = {
    pageId: '',
    workspace,
    canEdit: false,
    data: {
      citations: [
        {
          item_id: ITEM,
          page_id: null,
          whiteboard_id: null,
          readers: null,
          item: { state: 'available', id: ITEM, title: 'Release plan', kind: 'note' },
        },
      ],
      mentions: [],
      whiteboards: [],
      page_readers: null,
    },
    known: () => undefined,
    remember: () => {},
    expect: () => {},
  } as unknown as ReferencesValue
  return (
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <ShellPageContext.Provider value={{ workspace } as ShellPageValue}>
          <ReferencesContext.Provider value={references}>{children}</ReferencesContext.Provider>
        </ShellPageContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>
  )
}

describe('AssistantBody', () => {
  afterEach(() => void i18n.changeLanguage('en'))

  it('shows an answer with its citations as numbers that open the source', () => {
    const body = `Version 3.0 ships on March 3 [[memory:${ITEM}]].\n\nSources:\n1. [[memory:${ITEM}]]`
    render(wrap(<AssistantBody body={body} me="u1" />))
    const marker = screen.getByRole('link', { name: 'Source 1: Release plan' })
    expect(marker).toHaveTextContent('1')
    expect(marker).toHaveAttribute('href', `/w/acme/memories/${ITEM}`)
    // Against the word, the full stop right after; copied, the number keeps its brackets.
    expect(screen.getByText(/Version 3.0 ships/).textContent).toBe(
      'Version 3.0 ships on March 3[1].',
    )
    expect(screen.getByText('Sources')).toBeInTheDocument()
    expect(screen.getByText('Release plan')).toBeInTheDocument()
    expect(screen.queryByText(/Sources:/)).not.toBeInTheDocument()
  })

  it('says in Italian that nothing everyone here can read answers, and where to ask instead', async () => {
    await i18n.changeLanguage('it')
    render(
      wrap(
        <AssistantBody
          body="I could not find anything about this in what everyone in this conversation can access, so I would rather not guess."
          me="u1"
        />,
      ),
    )
    expect(screen.getByText(/Niente di ciò che tutti qui possono leggere/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Chiedi a Syna in privato/ })).toHaveAttribute(
      'href',
      '/w/acme/ask',
    )
  })

  it('tells who can set a model up, with the way there for an admin only', () => {
    const body =
      'I cannot answer yet: no language model is set up for this workspace. An admin can add one in the workspace settings, under Models.'
    const { unmount } = render(wrap(<AssistantBody body={body} me="u1" />, 'admin'))
    expect(screen.getByText(/A workspace admin can add one/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open Models' })).toHaveAttribute(
      'href',
      '/settings/w/acme/models?open=ws.modelAnswers',
    )
    unmount()
    render(wrap(<AssistantBody body={body} me="u1" />, 'viewer'))
    expect(screen.queryByRole('link', { name: 'Open Models' })).not.toBeInTheDocument()
  })

  it('keeps the quiet line of an answer withheld from the reader', () => {
    render(wrap(<AssistantBody body="" withheld me="u1" />))
    expect(screen.getByText(/This answer is not shown/)).toBeInTheDocument()
  })
})
