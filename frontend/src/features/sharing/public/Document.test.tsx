import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeAll, describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import { columnWidth, listsSubpages, PublicDocument } from './Document'
import type { DocNode } from './Document'

function block(content: DocNode): DocNode {
  return { type: 'blockContainer', attrs: { id: 'x' }, content: [content] }
}

function doc(...blocks: DocNode[]): DocNode {
  return { type: 'doc', content: [{ type: 'blockGroup', content: blocks.map(block) }] }
}

function renderDoc(content: DocNode) {
  return render(
    <MemoryRouter>
      <PublicDocument
        doc={content}
        pageHref={(id) => (id === 'p2' ? '/share/t/p2' : null)}
        pageTitle={(id) => (id === 'p2' ? 'Rollback plan' : null)}
      />
    </MemoryRouter>,
  )
}

beforeAll(async () => {
  await i18n.changeLanguage('en')
})

describe('PublicDocument', () => {
  it('keeps the room of a file the link does not serve, without saying what it was', () => {
    const { container } = renderDoc(
      doc({ type: 'image', attrs: { url: '', caption: 'Secret diagram', name: 'secret.png' } }),
    )
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('.media-placeholder')).not.toBeNull()
    expect(container.textContent).not.toContain('Secret')
  })

  it('shows a served image through its public address', () => {
    renderDoc(
      doc({
        type: 'image',
        attrs: { url: '/api/v1/public/shares/t/attachments/a', caption: 'Plan' },
      }),
    )
    expect(screen.getByRole('img', { name: 'Plan' })).toHaveAttribute(
      'src',
      '/api/v1/public/shares/t/attachments/a',
    )
  })

  it('links pages of the link and keeps the others and people as placeholders', () => {
    renderDoc(
      doc({
        type: 'paragraph',
        content: [
          { type: 'text', text: 'See ' },
          { type: 'pageMention', attrs: { pageId: 'p2' } },
          { type: 'text', text: ', ' },
          { type: 'mentionPlaceholder' },
          { type: 'text', text: ' and ask ' },
          { type: 'personPlaceholder' },
          { type: 'text', text: ' or Grace.' },
        ],
      }),
    )
    expect(screen.getByRole('link', { name: 'Rollback plan' })).toHaveAttribute(
      'href',
      '/share/t/p2',
    )
    expect(screen.getByText('Private page')).toBeInTheDocument()
    expect(screen.getByText('Someone')).toBeInTheDocument()
  })

  it('groups list items and shows checked items as done', () => {
    const { container } = renderDoc(
      doc(
        { type: 'bulletListItem', content: [{ type: 'text', text: 'one' }] },
        { type: 'bulletListItem', content: [{ type: 'text', text: 'two' }] },
        {
          type: 'checkListItem',
          attrs: { checked: true },
          content: [{ type: 'text', text: 'shipped' }],
        },
      ),
    )
    expect(container.querySelectorAll('ul')).toHaveLength(2)
    expect(container.querySelectorAll('ul')[0]!.querySelectorAll('li')).toHaveLength(2)
    expect(screen.getByRole('img', { name: 'Done' })).toBeInTheDocument()
  })

  it('lays columns out side by side in reading order, with their widths', () => {
    const paragraph = (text: string) =>
      block({ type: 'paragraph', content: [{ type: 'text', text }] })
    const { container } = renderDoc({
      type: 'doc',
      content: [
        {
          type: 'blockGroup',
          content: [
            paragraph('Above'),
            {
              type: 'columnList',
              content: [
                { type: 'column', attrs: { width: 1.5 }, content: [paragraph('Left')] },
                { type: 'column', content: [paragraph('Right'), paragraph('More')] },
              ],
            },
          ],
        },
      ],
    })
    const columns = container.querySelectorAll('.columns > .column')
    expect(columns).toHaveLength(2)
    expect((columns[0] as HTMLElement).style.getPropertyValue('--column-width')).toBe('1.5')
    expect(columns[1]!.textContent).toBe('RightMore')
    expect(container.textContent).toBe('AboveLeftRightMore')
  })

  it('gives a lone column the full width', () => {
    const { container } = renderDoc({
      type: 'doc',
      content: [
        {
          type: 'blockGroup',
          content: [
            {
              type: 'columnList',
              content: [
                {
                  type: 'column',
                  attrs: { width: 0.5 },
                  content: [
                    block({ type: 'paragraph', content: [{ type: 'text', text: 'Alone' }] }),
                  ],
                },
              ],
            },
          ],
        },
      ],
    })
    expect(container.querySelector('.columns')).toBeNull()
    expect(container.textContent).toBe('Alone')
  })

  it('lists in place of the child pages block only the sub-pages the link serves', () => {
    const content = doc({ type: 'childPages' })
    const { container, unmount } = render(
      <MemoryRouter>
        <PublicDocument
          doc={content}
          pageHref={(id) => `/share/t/${id}`}
          pageTitle={(id) => (id === 'p2' ? 'Rollback plan' : '')}
          subpages={['p2', 'p3']}
        />
      </MemoryRouter>,
    )
    const links = screen.getAllByRole('link')
    expect(links.map((link) => [link.textContent, link.getAttribute('href')])).toEqual([
      ['Rollback plan', '/share/t/p2'],
      ['Untitled', '/share/t/p3'],
    ])
    expect(listsSubpages(content)).toBe(true)
    unmount()

    // Nothing served below the page: nothing at all, not even a heading.
    const none = renderDoc(content)
    expect(none.container.textContent).toBe('')
    expect(container).toBeTruthy()
    expect(listsSubpages(doc({ type: 'paragraph' }))).toBe(false)
  })

  it('reads a width that is not a positive number as an even share', () => {
    for (const width of [undefined, 0, -1, 'wide', Number.NaN, Infinity]) {
      expect(columnWidth({ type: 'column', attrs: { width } })).toBe(1)
    }
    expect(columnWidth({ type: 'column', attrs: { width: '0.75' } })).toBe(0.75)
  })
})
