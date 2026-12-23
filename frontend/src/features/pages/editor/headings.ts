export interface HeadingLike {
  id: string
  type: string
  props?: Record<string, unknown>
  content?: unknown
  children?: HeadingLike[]
}

function textOf(content: unknown): string {
  if (typeof content === 'string') return content
  if (!Array.isArray(content)) return ''
  return content
    .map((part: { text?: string; content?: unknown }) => part.text ?? textOf(part.content))
    .join('')
}

/** The headings of a document in reading order, columns and nested blocks included. */
export function headingsOf(blocks: HeadingLike[]): { id: string; text: string; level: number }[] {
  return blocks.flatMap((block) => {
    const text = block.type === 'heading' ? textOf(block.content).trim() : ''
    const own = text ? [{ id: block.id, text, level: Number(block.props?.level) || 1 }] : []
    return [...own, ...headingsOf(block.children ?? [])]
  })
}
