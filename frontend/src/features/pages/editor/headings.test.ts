import { describe, expect, it } from 'vitest'
import { headingsOf } from './headings'

const heading = (id: string, text: string, level = 2) => ({
  id,
  type: 'heading',
  props: { level },
  content: [{ type: 'text', text }],
})

describe('the outline of a page', () => {
  it('follows columns and nested blocks, and leaves out what a living block wrote', () => {
    const blocks = [
      heading('a', 'Plan', 1),
      {
        id: 'columns',
        type: 'columnList',
        children: [{ id: 'c', type: 'column', children: [heading('b', 'Risks')] }],
      },
      {
        id: 'living',
        type: 'livingBlock',
        children: [heading('n', '42,300'), heading('t', 'Contracts', 3)],
      },
      heading('z', 'Next'),
    ]
    expect(headingsOf(blocks)).toEqual([
      { id: 'a', text: 'Plan', level: 1 },
      { id: 'b', text: 'Risks', level: 2 },
      { id: 'z', text: 'Next', level: 2 },
    ])
  })
})
