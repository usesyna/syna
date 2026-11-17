import { describe, expect, it } from 'vitest'
import { columnListOf, findBlock } from './blocks'
import type { BlockLike } from './blocks'

const block = (id: string, type = 'paragraph', children: BlockLike[] = []): BlockLike => ({
  id,
  type,
  children,
})

const page = [
  block('intro'),
  block('row', 'columnList', [
    block('left', 'column', [block('a'), block('living', 'livingBlock')]),
    block('right', 'column', [block('b', 'paragraph', [block('nested')])]),
  ]),
  block('end', 'livingBlock'),
]

function parentOf(id: string): BlockLike | undefined {
  const walk = (blocks: BlockLike[], parent?: BlockLike): BlockLike | undefined => {
    for (const child of blocks) {
      if (child.id === id) return parent
      const found = walk(child.children, child)
      if (found) return found
    }
    return undefined
  }
  return walk(page)
}

describe('findBlock', () => {
  it('finds blocks inside columns, in reading order', () => {
    expect(findBlock(page, (b) => b.type === 'livingBlock')?.id).toBe('living')
    expect(findBlock(page, (b) => b.id === 'nested')?.id).toBe('nested')
    expect(findBlock(page, (b) => b.id === 'missing')).toBeUndefined()
  })
})

describe('columnListOf', () => {
  it('names the column list around a block, however deep', () => {
    expect(columnListOf('a', parentOf)).toBe('row')
    expect(columnListOf('nested', parentOf)).toBe('row')
    expect(columnListOf('intro', parentOf)).toBeNull()
    expect(columnListOf('end', parentOf)).toBeNull()
  })
})
