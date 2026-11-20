/**
 * The Markdown of an answer: a safe subset (emphasis, headings, lists, tables, code, quotes),
 * with citations like [1] or [2, 3] turned into `cite` elements wherever they stand in the text.
 */
import { segments } from './answer'

interface Node {
  type: string
  value?: string
  children?: Node[]
  data?: { hName: string; hProperties?: Record<string, unknown> }
}

const TEXT_BLOCKS = new Set(['paragraph', 'heading', 'tableCell'])

/** A remark plugin: citations in text become `<cite numbers="1,2">`; the caret ends the last line of text. */
export function answerPlugin(options: { caret: boolean }) {
  return () => (tree: Node) => {
    citations(tree)
    if (options.caret) placeCaret(tree)
  }
}

function citations(node: Node) {
  if (!node.children) return
  node.children = node.children.flatMap((child): Node[] => {
    if (child.type !== 'text' || !child.value) {
      citations(child)
      return [child]
    }
    return segments(child.value).map((segment): Node => {
      if ('text' in segment) return { type: 'text', value: segment.text }
      return {
        type: 'cite',
        data: { hName: 'cite', hProperties: { numbers: segment.cite.join(',') } },
      }
    })
  })
}

function placeCaret(root: Node) {
  const caret: Node = { type: 'caret', data: { hName: 'caret' } }
  let node = root
  for (;;) {
    const last = node.children?.at(-1)
    if (!last?.children) return
    if (TEXT_BLOCKS.has(last.type)) {
      last.children.push(caret)
      return
    }
    node = last
  }
}

const SEPARATOR = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/

/**
 * The text to show while the answer is written: a table that has no header and separator
 * rows yet, or a row cut short, waits instead of showing as text with bars.
 */
export function settled(text: string): string {
  const lines = text.split('\n')
  let end = lines.length
  while (end > 0 && lines[end - 1]!.trim() === '') end--
  let start = end
  while (start > 0 && lines[start - 1]!.trim().startsWith('|')) start--
  if (start === end) return text
  const cut = !text.endsWith('\n') && !lines[end - 1]!.trim().endsWith('|')
  const table = lines.slice(start, cut ? end - 1 : end)
  if (table.length < 2 || !SEPARATOR.test(table[1]!)) return lines.slice(0, start).join('\n')
  return cut ? lines.slice(0, end - 1).join('\n') : text
}
