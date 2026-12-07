import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import { DerivedFrom, OutdatedMark } from './summary'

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
