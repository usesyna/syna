import { BlockNoteEditor } from '@blocknote/core'
import { render, screen } from '@testing-library/react'
import { beforeAll, describe, expect, it } from 'vitest'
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

describe('GuideEditor', () => {
  it('lays out the guide the server returns, with the blocks of a page', async () => {
    const { container } = render(<GuideEditor content={GUIDE} editable={false} />)
    expect(await screen.findByText('Kitchen')).toBeInTheDocument()
    expect(screen.getByText('Recipes').tagName).toBe('STRONG')
    expect(screen.getByText('Ask before you trash a page.')).toBeInTheDocument()
    expect(container.querySelector('[data-content-type="callout"]')).not.toBeNull()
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
