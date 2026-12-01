import { render } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { ExcerptText } from './ExcerptText'

const PAGE = '349f36f8-1c2d-4e5f-8a9b-0c1d2e3f4a5b'
const BOARD = '11111111-2222-4333-8444-555555555555'

vi.mock('@/features/pages/api', () => ({
  usePage: (id: string) => ({ data: id === PAGE ? { title: 'Launch plan' } : undefined }),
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

  await i18n.changeLanguage('it')
  rerender(<ExcerptText text={`Vedi [[whiteboard:${BOARD}]]`} />)
  expect(container).toHaveTextContent('Vedi una lavagna')
})
