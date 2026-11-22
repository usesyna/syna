import type { PageBlock } from './schema'

/** A block of the editor as far as walking the document goes: its type, id and children. */
export interface BlockLike {
  id: string
  type: string
  children: BlockLike[]
}

/**
 * The first block, in reading order, for which `matches` holds: blocks inside
 * columns and other nested blocks included, not only those at the top of the page.
 */
export function findBlock<B extends BlockLike>(
  blocks: readonly B[],
  matches: (block: B) => boolean,
): B | undefined {
  for (const block of blocks) {
    if (matches(block)) return block
    const found = findBlock(block.children as B[], matches)
    if (found) return found
  }
  return undefined
}

/** The column list a block sits in, from the chain of its parents; null outside columns. */
export function columnListOf(
  blockId: string,
  parentOf: (id: string) => BlockLike | undefined,
): string | null {
  let current = parentOf(blockId)
  while (current) {
    if (current.type === 'columnList') return current.id
    current = parentOf(current.id)
  }
  return null
}

/** Empty paragraphs and column wrappers alone do not make a page ready for review. */
export function hasPageContent(blocks: readonly PageBlock[]): boolean {
  return blocks.some((block) => {
    if (block.type === 'column' || block.type === 'columnList') {
      return hasPageContent(block.children ?? [])
    }
    if (block.type !== 'paragraph') return true
    const { content } = block
    const hasInline =
      typeof content === 'string'
        ? Boolean(content.trim())
        : content?.some((inline) =>
            typeof inline === 'string'
              ? Boolean(inline.trim())
              : inline.type !== 'text' || Boolean(inline.text?.trim()),
          )
    return Boolean(hasInline) || hasPageContent(block.children ?? [])
  })
}
