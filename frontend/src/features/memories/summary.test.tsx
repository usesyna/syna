import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useState } from 'react'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  MenuReturnFocus,
  useOpenAfterMenu,
} from '@/components/ui/DropdownMenu'
import i18n from '@/i18n'
import { DerivedFrom, OutdatedMark, RedoDialog, SourcesDialog } from './summary'
import type { DerivedSource, RedoTarget, Summary } from './summary'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function source(id: string, title: string): DerivedSource {
  return {
    item_id: id,
    kind: 'source',
    workspace_id: 'w',
    project_id: 'p',
    title,
    source_type: 'manual',
    item_type: 'note',
    url: null,
    page_id: null,
    whiteboard_id: null,
  }
}

function summaryOf(revision: string, sources: DerivedSource[]): Summary {
  return {
    item_id: 'mirror',
    needs_redo: false,
    possibly_stale: false,
    derived_from: sources,
    redo_note: null,
    redo_requested_by_agent: null,
    redo_requested_at: null,
    revision,
  }
}

describe('summary marks', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })

  it('says nothing of a summary that holds', () => {
    const { container } = render(
      <OutdatedMark item={{ needs_redo: false, possibly_stale: false }} />,
    )
    expect(container).toBeEmptyDOMElement()
  })

  it('tells why a summary may be outdated', () => {
    render(<OutdatedMark item={{ needs_redo: true, possibly_stale: true }} />)
    const mark = screen.getByText('May be outdated')
    expect(mark).toHaveAttribute(
      'title',
      'Someone asked for it to be redone. A source changed after it was written.',
    )
  })

  it('names the sources it was derived from, untitled ones included', () => {
    render(
      <DerivedFrom
        sources={[
          {
            item_id: 'a',
            kind: 'source',
            workspace_id: 'w',
            project_id: 'p',
            title: 'Budget table',
            source_type: 'manual',
            item_type: 'note',
            url: null,
            page_id: null,
            whiteboard_id: null,
          },
          {
            item_id: 'b',
            kind: 'page',
            workspace_id: 'w',
            project_id: 'p',
            title: null,
            source_type: 'page',
            item_type: 'page',
            url: null,
            page_id: 'page-b',
            whiteboard_id: null,
          },
        ]}
        link={(source, title) => <a href={`#${source.item_id}`}>{title}</a>}
      />,
    )
    expect(screen.getByText('Derived from')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Budget table' })).toHaveAttribute('href', '#a')
    expect(screen.getByRole('link', { name: 'Untitled' })).toHaveAttribute('href', '#b')
  })
})

describe('sources editor', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })

  function editor(summary: Summary | undefined, target: RedoTarget = { kind: 'page', id: 'page' }) {
    return (
      <QueryClientProvider client={new QueryClient()}>
        <SourcesDialog
          target={target}
          workspaceId="w"
          summary={summary}
          open
          onOpenChange={() => {}}
        />
      </QueryClientProvider>
    )
  }

  it('waits for the sources before they can be edited', () => {
    render(editor(undefined))
    expect(screen.getByText('Loading the sources…')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Save sources' })).toBeNull()
  })

  it('saves the list it loaded, against the revision it was loaded at', async () => {
    const sent: unknown[] = []
    vi.stubGlobal('fetch', async (request: Request) => {
      expect(new URL(request.url).pathname).toBe('/api/v1/pages/page/summary/sources')
      sent.push(await request.json())
      return Response.json(summaryOf('r3', []), { status: 409 })
    })
    const view = render(editor(summaryOf('r1', [source('a', 'Budget table')])))
    // Read again meanwhile: someone else added a source. The form keeps what it showed.
    view.rerender(editor(summaryOf('r2', [source('a', 'Budget table'), source('b', 'Venue')])))
    expect(screen.queryByText('Venue')).toBeNull()

    await userEvent.click(screen.getByRole('button', { name: 'Save sources' }))
    await waitFor(() => expect(sent).toEqual([{ source_ids: ['a'], revision: 'r1' }]))
    expect(
      await screen.findByText('It changed while you were looking at it: check it again.'),
    ).toBeVisible()
  })
  it('corrects what a fact is drawn from, searching only sources and pages', async () => {
    const requests: string[] = []
    vi.stubGlobal('fetch', async (request: Request) => {
      const url = new URL(request.url)
      requests.push(`${request.method} ${url.pathname}${url.search}`)
      if (url.pathname === '/api/v1/search/suggest') return Response.json([])
      return Response.json(summaryOf('r2', []))
    })
    render(editor(summaryOf('r1', [source('a', 'Budget table')]), { kind: 'fact', id: 'fact' }))
    expect(screen.getByText('What this fact is drawn from')).toBeVisible()
    await userEvent.type(screen.getByRole('searchbox', { name: 'Find an item' }), 'Venue')
    await waitFor(() =>
      expect(requests.some((entry) => entry.includes('/search/suggest'))).toBe(true),
    )
    const suggest = requests.find((entry) => entry.includes('/search/suggest'))!
    expect(suggest).toContain('kind=source')
    expect(suggest).toContain('kind=page')
    expect(suggest).not.toContain('kind=fact')

    await userEvent.click(screen.getByRole('button', { name: 'Remove Budget table' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save sources' }))
    await waitFor(() => expect(requests).toContain('PUT /api/v1/memory/items/fact/summary/sources'))
  })
})

describe('asking for a redo', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })

  it('starts in the note, not on the close button', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <RedoDialog target={{ kind: 'page', id: 'page' }} open onOpenChange={() => {}} />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(screen.getByLabelText(/What needs to change/)).toHaveFocus())
  })

  it('starts in the note when chosen in a menu, and gives the focus back to its button', async () => {
    const user = userEvent.setup()
    function PageMenu() {
      const [asking, setAsking] = useState(false)
      const { trigger, ...afterMenu } = useOpenAfterMenu()
      return (
        <QueryClientProvider client={new QueryClient()}>
          <MenuReturnFocus value={afterMenu.returnFocus}>
            <DropdownMenu>
              <DropdownMenuTrigger ref={trigger}>Page actions</DropdownMenuTrigger>
              <DropdownMenuContent onCloseAutoFocus={afterMenu.onCloseAutoFocus}>
                <DropdownMenuItem onSelect={() => afterMenu.later(() => setAsking(true))}>
                  Ask for a redo
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
            <RedoDialog
              target={{ kind: 'page', id: 'page' }}
              open={asking}
              onOpenChange={setAsking}
            />
          </MenuReturnFocus>
        </QueryClientProvider>
      )
    }
    render(<PageMenu />)
    const trigger = screen.getByRole('button', { name: 'Page actions' })
    trigger.focus()
    await user.keyboard('{Enter}')
    expect(screen.getByRole('menuitem', { name: 'Ask for a redo' })).toHaveFocus()
    await user.keyboard('{Enter}')
    const dialog = await screen.findByRole('dialog', { name: 'Ask for a redo' })
    await waitFor(() => expect(screen.getByLabelText(/What needs to change/)).toHaveFocus())
    // The closing menu does not take the focus back once the dialog is open.
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(screen.getByLabelText(/What needs to change/)).toHaveFocus()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(dialog).not.toBeInTheDocument())
    await waitFor(() => expect(trigger).toHaveFocus())
  })
})
