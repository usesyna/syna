import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { ScopeFrame } from './ScopeFrame'

vi.mock('@/features/review/api', () => ({ useReviewCount: () => ({ data: 0 }) }))
vi.mock('@/features/shell/WorkspaceContext', () => ({
  useCurrentWorkspace: () => ({ id: 'w1', slug: 'acme' }),
}))

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

function show(props: { sourcesAttention?: boolean; sourcesSorting?: number }) {
  render(
    <MemoryRouter>
      <ScopeFrame title="All projects" tabs={['overview', 'sources']} {...props}>
        <p>content</p>
      </ScopeFrame>
    </MemoryRouter>,
  )
}

it('counts on the sources tab the items waiting to be sorted', () => {
  show({ sourcesSorting: 5 })
  const tab = screen.getByRole('link', { name: /Sources/ })
  expect(tab).toHaveTextContent('5')
  expect(tab).toHaveAccessibleName('Sources5 to sort')
})

it('keeps a quiet dot for a source in trouble with nothing to sort', () => {
  show({ sourcesAttention: true })
  expect(screen.getByRole('link', { name: 'SourcesA source needs attention' })).toBeVisible()
})

it('shows a failing source next to the count of items to sort', () => {
  show({ sourcesAttention: true, sourcesSorting: 2 })
  expect(screen.getByRole('link', { name: /Sources/ })).toHaveAccessibleName(
    'Sources2 to sortA source needs attention',
  )
})
