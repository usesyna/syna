import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { useReferences } from '@/features/pages/editor/references'
import { MessagePageMention } from './references'

vi.mock('@/features/pages/editor/ReferenceChips', () => ({
  PageMentionView: () => <span>Page chip</span>,
}))

vi.mock('@/features/pages/editor/references', () => ({
  useReferences: vi.fn(),
}))

describe('MessagePageMention', () => {
  it('removes a stale page chip when the reference becomes restricted', () => {
    const pageId = 'c9dd15b3-ea5e-4516-8adc-79dd47cef8c9'
    const mock = vi.mocked(useReferences)
    const state = (value: 'available' | 'restricted') =>
      ({ data: { mentions: [{ page_id: pageId, state: value }] } }) as ReturnType<
        typeof useReferences
      >

    mock.mockReturnValue(state('available'))
    const { container, rerender } = render(<MessagePageMention pageId={pageId} />)
    expect(screen.getByText('Page chip')).toBeVisible()

    mock.mockReturnValue(state('restricted'))
    rerender(<MessagePageMention pageId={pageId} />)
    expect(container).toBeEmptyDOMElement()
  })
})
