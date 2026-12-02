import { BlockNoteEditor } from '@blocknote/core'
import { act, render, screen } from '@testing-library/react'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { dictionaryFor } from './dictionary'
import GuideEditor from './GuideEditor'
import { pageExtensions, pageSchema } from './schema'
import type { PageEditor } from './schema'
import { textSlashMenuItems } from './suggestionMenus'

beforeAll(async () => {
  await i18n.changeLanguage('en')
})

function block(id: string, type: string, attrs: Record<string, unknown>, content: unknown[]) {
  return { type: 'blockContainer', attrs: { id }, content: [{ type, attrs, content }] }
}

const PLAIN = { backgroundColor: 'default', textColor: 'default', textAlignment: 'left' }

// A guide as the server returns it (backend syna.agent_guides, markdown_to_page_content).
const GUIDE = {
  type: 'doc',
  content: [
    {
      type: 'blockGroup',
      content: [
        block('a', 'heading', { ...PLAIN, level: 2 }, [{ type: 'text', text: 'Kitchen' }]),
        block('b', 'paragraph', PLAIN, [
          { type: 'text', text: 'Recipes live in the ' },
          { type: 'text', text: 'Recipes', marks: [{ type: 'bold' }] },
          { type: 'text', text: ' database.' },
        ]),
        block('c', 'callout', { tone: 'warning' }, [
          { type: 'text', text: 'Ask before you trash a page.' },
        ]),
      ],
    },
  ],
}

const NEWER = {
  type: 'doc',
  content: [
    {
      type: 'blockGroup',
      content: [block('d', 'heading', { ...PLAIN, level: 2 }, [{ type: 'text', text: 'Pantry' }])],
    },
  ],
}

describe('GuideEditor', () => {
  it('takes the light or dark look of the app, not of the system', async () => {
    const system = vi.spyOn(window, 'matchMedia').mockImplementation(
      (query) =>
        ({
          matches: query.includes('dark'),
          media: query,
          addEventListener: () => {},
          removeEventListener: () => {},
          addListener: () => {},
          removeListener: () => {},
        }) as unknown as MediaQueryList,
    )
    const { container } = render(<GuideEditor content={GUIDE} editable={false} />)
    expect(await screen.findByText('Kitchen')).toBeInTheDocument()
    const view = container.querySelector('.bn-container')!
    expect(view).toHaveClass('light')
    expect(view).not.toHaveClass('dark')
    system.mockRestore()
  })

  it('lays out the guide the server returns, with the blocks of a page', async () => {
    const { container } = render(<GuideEditor content={GUIDE} editable={false} />)
    expect(await screen.findByText('Kitchen')).toBeInTheDocument()
    expect(screen.getByText('Recipes').tagName).toBe('STRONG')
    expect(screen.getByText('Ask before you trash a page.')).toBeInTheDocument()
    expect(container.querySelector('[data-content-type="callout"]')).not.toBeNull()
  })

  it('shows a newer guide of the server, as a reader and in an editor without a draft', async () => {
    for (const editable of [false, true]) {
      const onChange = vi.fn()
      const { rerender, unmount } = render(
        <GuideEditor content={GUIDE} editable={editable} onChange={onChange} />,
      )
      expect(await screen.findByText('Kitchen')).toBeInTheDocument()
      // The cached guide first, then the one a refetch brings.
      rerender(<GuideEditor content={NEWER} editable={editable} onChange={onChange} />)
      expect(await screen.findByText('Pantry')).toBeInTheDocument()
      expect(screen.queryByText('Kitchen')).toBeNull()
      expect(onChange).not.toHaveBeenCalled()
      unmount()
    }
  })

  it('keeps a draft when a newer guide comes', async () => {
    const { rerender } = render(<GuideEditor content={GUIDE} editable dirty />)
    expect(await screen.findByText('Kitchen')).toBeInTheDocument()
    rerender(<GuideEditor content={NEWER} editable dirty />)
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(screen.getByText('Kitchen')).toBeInTheDocument()
    expect(screen.queryByText('Pantry')).toBeNull()
  })

  it('keeps what it shows when the language changes', async () => {
    try {
      const { rerender, unmount } = render(<GuideEditor content={GUIDE} editable />)
      expect(await screen.findByText('Kitchen')).toBeInTheDocument()
      rerender(<GuideEditor content={NEWER} editable />)
      expect(await screen.findByText('Pantry')).toBeInTheDocument()
      // A new editor opens in the other language: it keeps the newer guide.
      await act(() => i18n.changeLanguage('it'))
      rerender(<GuideEditor content={NEWER} editable />)
      expect(await screen.findByText('Pantry')).toBeInTheDocument()
      expect(screen.queryByText('Kitchen')).toBeNull()
      unmount()

      // Nor does a draft started over the newer guide go back to the first one.
      const draft = render(<GuideEditor content={GUIDE} editable />)
      expect(await screen.findByText('Kitchen')).toBeInTheDocument()
      draft.rerender(<GuideEditor content={NEWER} editable />)
      expect(await screen.findByText('Pantry')).toBeInTheDocument()
      draft.rerender(<GuideEditor content={NEWER} editable dirty />)
      await act(() => i18n.changeLanguage('en'))
      draft.rerender(<GuideEditor content={NEWER} editable dirty />)
      expect(await screen.findByText('Pantry')).toBeInTheDocument()
      expect(screen.queryByText('Kitchen')).toBeNull()
      draft.unmount()
    } finally {
      await i18n.changeLanguage('en')
    }
  })

  it('opens empty without a guide', async () => {
    const { container } = render(<GuideEditor content={null} editable />)
    expect(container.querySelector('.syna-editor')).not.toBeNull()
  })
})

describe('textSlashMenuItems', () => {
  it('offers the text blocks and the callout, never files, sub-pages or embeds', () => {
    const t = i18n.getFixedT('en', 'pages')
    const editor = BlockNoteEditor.create({
      schema: pageSchema,
      extensions: pageExtensions,
      dictionary: dictionaryFor('en', t),
    }) as unknown as PageEditor
    const titles = textSlashMenuItems(editor, t).map((item) => item.title)
    expect(titles).toContain(t('editor.callout'))
    expect(titles).toContain('2 columns')
    expect(titles.indexOf(t('editor.callout'))).toBe(titles.indexOf('Quote') + 1)
    for (const absent of ['Image', 'File', 'Video', 'Audio', t('editor.childPages')]) {
      expect(titles).not.toContain(absent)
    }
    expect(titles).not.toContain(t('references.cite'))
  })
})
