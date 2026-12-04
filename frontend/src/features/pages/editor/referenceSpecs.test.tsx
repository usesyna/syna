import { BlockNoteEditor } from '@blocknote/core'
import { withCollaboration } from '@blocknote/core/yjs'
import { BlockNoteView } from '@blocknote/mantine'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ComponentProps } from 'react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import * as Y from 'yjs'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { PageMentionView } from './ReferenceChips'
import { ReferencesContext } from './references'
import type { PageMentionRef, ReferencesValue } from './references'
import { pageSchema } from './schema'
import { PAGE_FRAGMENT } from './writingEditor'

type PageMentionViewProps = ComponentProps<typeof PageMentionView>
type MentionInput = Pick<PageMentionRef, 'page_id' | 'state'> & Partial<PageMentionRef>

it.each([
  ['pageMention', 'pageId'],
  ['memoryCitation', 'itemId'],
])('renders and syncs formatting on a %s atom', async (kind, idAttr) => {
  const source = new Y.Doc()
  const group = new Y.XmlElement('blockGroup')
  source.getXmlFragment(PAGE_FRAGMENT).insert(0, [group])
  const block = new Y.XmlElement('blockContainer')
  group.insert(0, [block])
  block.setAttribute('id', 'host')
  const paragraph = new Y.XmlElement('paragraph')
  block.insert(0, [paragraph])
  const atom = new Y.XmlElement<{ [key: string]: string | { type: string }[] }>(kind)
  // Yjs types insert() for string attributes even though elements can hold arrays.
  paragraph.insert(0, [atom as Y.XmlElement])
  const marks = ['bold', 'italic', 'strike', 'code'].map((type) => ({ type }))
  atom.setAttribute(idAttr, 'before')
  atom.setAttribute('marks', marks)

  const doc = new Y.Doc()
  Y.applyUpdate(doc, Y.encodeStateAsUpdate(source))
  doc.on('update', (update: Uint8Array) => Y.applyUpdate(source, update))
  const editor = BlockNoteEditor.create(
    withCollaboration({
      schema: pageSchema,
      collaboration: {
        fragment: doc.getXmlFragment(PAGE_FRAGMENT),
        user: { name: 'Ada', color: '#000' },
      },
    }),
  )
  const view = render(
    <MemoryRouter>
      <BlockNoteView editor={editor} formattingToolbar={false} />
    </MemoryRouter>,
  )
  try {
    await waitFor(() => {
      for (const tag of ['strong', 'em', 's', 'code']) {
        expect(view.container.querySelector(`.syna-reference ${tag}`)).toBeInTheDocument()
      }
    })
    act(() => {
      editor.transact((tr) => {
        tr.doc.descendants((node, pos) => {
          if (node.type.name === kind)
            tr.setNodeMarkup(pos, undefined, { ...node.attrs, [idAttr]: 'after' })
        })
      })
    })
    expect(atom.getAttribute(idAttr)).toBe('after')
    expect(atom.getAttribute('marks')).toEqual(marks)
  } finally {
    view.unmount()
    doc.destroy()
    source.destroy()
  }
})

it('syncs whether a page link cuts its title short', async () => {
  const source = new Y.Doc()
  const group = new Y.XmlElement('blockGroup')
  source.getXmlFragment(PAGE_FRAGMENT).insert(0, [group])
  const block = new Y.XmlElement('blockContainer')
  group.insert(0, [block])
  block.setAttribute('id', 'host')
  const paragraph = new Y.XmlElement('paragraph')
  block.insert(0, [paragraph])
  const compact = new Y.XmlElement<{ [key: string]: string | boolean }>('pageMention')
  const plain = new Y.XmlElement<{ [key: string]: string | boolean }>('pageMention')
  paragraph.insert(0, [compact as Y.XmlElement, plain as Y.XmlElement])
  compact.setAttribute('pageId', 'short')
  compact.setAttribute('compact', true)
  plain.setAttribute('pageId', 'written-before')

  const doc = new Y.Doc()
  Y.applyUpdate(doc, Y.encodeStateAsUpdate(source))
  doc.on('update', (update: Uint8Array) => Y.applyUpdate(source, update))
  const editor = BlockNoteEditor.create(
    withCollaboration({
      schema: pageSchema,
      collaboration: {
        fragment: doc.getXmlFragment(PAGE_FRAGMENT),
        user: { name: 'Ada', color: '#000' },
      },
    }),
  )
  const view = render(
    <MemoryRouter>
      <BlockNoteView editor={editor} formattingToolbar={false} />
    </MemoryRouter>,
  )
  const read = () => {
    const found: Record<string, unknown> = {}
    editor.transact((tr) => {
      tr.doc.descendants((node) => {
        if (node.type.name === 'pageMention') found[node.attrs.pageId] = node.attrs.compact
      })
    })
    return found
  }
  try {
    await waitFor(() => expect(read()).toEqual({ short: true, 'written-before': false }))
    act(() => {
      editor.transact((tr) => {
        tr.doc.descendants((node, pos) => {
          if (node.type.name === 'pageMention')
            tr.setNodeAttribute(pos, 'compact', !node.attrs.compact)
        })
      })
    })
    expect(compact.getAttribute('compact')).toBe(false)
    expect(plain.getAttribute('compact')).toBe(true)
  } finally {
    view.unmount()
    doc.destroy()
    source.destroy()
  }
})

function renderMention(input: MentionInput, props: Partial<PageMentionViewProps> = {}) {
  const mention: PageMentionRef = {
    icon: null,
    kind: null,
    level_rank: null,
    project_id: null,
    title: null,
    ...input,
  }
  const value = {
    pageId: 'host',
    workspace: { id: 'w1', slug: 'acme' } as Workspace,
    canEdit: true,
    data: { citations: [], mentions: [mention], whiteboards: [], page_readers: null },
    known: () => undefined,
    remember: () => {},
    expect: () => {},
  } as ReferencesValue
  return render(
    <MemoryRouter>
      <TooltipProvider>
        <ReferencesContext.Provider value={value}>
          <PageMentionView pageId={mention.page_id} {...props} />
        </ReferencesContext.Provider>
      </TooltipProvider>
    </MemoryRouter>,
  )
}

describe('PageMentionView', () => {
  it('shows the title of a page in the trash, struck through, without opening it', () => {
    const view = renderMention({ page_id: 'old', state: 'removed', title: 'Old plan' })
    const chip = screen.getByText('Old plan').parentElement
    expect(chip).toHaveClass('[&>span]:line-through')
    expect(chip).toHaveAccessibleDescription('Page deleted')
    expect(view.container.querySelector('a')).toBeNull()
  })

  it('says a page purged for good was deleted, naming nothing', () => {
    const view = renderMention({ page_id: 'gone', state: 'removed' })
    expect(screen.getByText('Page deleted')).toBeInTheDocument()
    expect(view.container.querySelector('a')).toBeNull()
  })

  it('shows the whole title unless the link is compact', () => {
    const mention: MentionInput = { page_id: 'p', state: 'available', title: 'A long title' }
    const full = renderMention(mention)
    expect(full.getByRole('link')).not.toHaveClass('max-w-[min(24rem,calc(100%-1ch))]')
    full.unmount()
    const short = renderMention(mention, { compact: true })
    expect(short.getByRole('link')).toHaveClass('max-w-[min(24rem,calc(100%-1ch))]')
  })

  it('offers to shorten or show the title only where the link can be changed', async () => {
    const user = userEvent.setup()
    const toggle = vi.fn()
    const mention: MentionInput = { page_id: 'p', state: 'available', title: 'Plan' }
    const editable = renderMention(mention, { onToggleCompact: toggle })
    await user.hover(editable.getByRole('link'))
    await user.click(await screen.findByRole('button', { name: 'Shorten title' }))
    expect(toggle).toHaveBeenCalledOnce()
    editable.unmount()

    const compact = renderMention(mention, { compact: true, onToggleCompact: toggle })
    await user.hover(compact.getByRole('link'))
    expect(await screen.findByRole('button', { name: 'Show full title' })).toBeInTheDocument()
    compact.unmount()

    const readOnly = renderMention(mention)
    await user.hover(readOnly.getByRole('link'))
    await new Promise((resolve) => setTimeout(resolve, 600))
    expect(screen.queryByRole('button')).toBeNull()
  })
})
