import { render } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { ExcerptText } from './ExcerptText'

const PAGE = '349f36f8-1c2d-4e5f-8a9b-0c1d2e3f4a5b'
const BOARD = '11111111-2222-4333-8444-555555555555'

const lookup = vi.hoisted(() => ({ isError: false }))
vi.mock('@/features/pages/api', () => ({
  usePage: (id: string) => ({
    data: id === PAGE ? { title: 'Launch plan', trashed_at: null } : undefined,
    isError: lookup.isError,
  }),
}))

it('reads page references as their titles and other references as words, never as codes', async () => {
  await i18n.changeLanguage('en')
  const { container, rerender } = render(
    <ExcerptText text={`See [[page:${PAGE}]] and [[whiteboard:${BOARD}]], [[here]]`} />,
  )
  expect(container).toHaveTextContent('See Launch plan and a whiteboard, @here')

  // An excerpt cut inside a reference does not show half its code.
  rerender(<ExcerptText text={`Notes on [[page:${PAGE.slice(0, 12)}`} />)
  expect(container).toHaveTextContent('Notes on …')
  expect(container.textContent).not.toContain('[[')

  // Brackets of ordinary prose are not a reference.
  rerender(<ExcerptText text="Use [[ for links" />)
  expect(container).toHaveTextContent('Use [[ for links')
  rerender(<ExcerptText text="Ends with [[note" />)
  expect(container).toHaveTextContent('Ends with [[note')
  rerender(<ExcerptText text="Ends with [[page:abc]" />)
  expect(container).toHaveTextContent('Ends with [[page:abc]')
  rerender(<ExcerptText text={`Cut at [[page:${PAGE}]`} />)
  expect(container).toHaveTextContent('Cut at …')

  // Access lost since: the title seen before is not shown again.
  lookup.isError = true
  rerender(<ExcerptText text={`See [[page:${PAGE}]]`} />)
  expect(container).toHaveTextContent('See a page')
  lookup.isError = false

  await i18n.changeLanguage('it')
  rerender(<ExcerptText text={`Vedi [[whiteboard:${BOARD}]]`} />)
  expect(container).toHaveTextContent('Vedi una lavagna')
})
