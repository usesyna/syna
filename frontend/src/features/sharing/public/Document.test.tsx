import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeAll, describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import { PublicDocument } from './Document'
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
})
