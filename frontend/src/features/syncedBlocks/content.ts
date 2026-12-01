import type { PageBlock } from '@/features/pages/editor/schema'
import type { SyncedBlock, SyncedBlockRevision } from './api'

/** "Label: rest" splits into a bold label and the rest, as the block shows its lines. */
export function splitLine(line: string): [string, string] {
  const at = line.indexOf(':')
  return at > 0 ? [line.slice(0, at + 1), line.slice(at + 1)] : ['', line]
}

/** The content as ordinary blocks of the page: the title in bold, then one bullet per line. */
export function localBlocks({ title, lines }: Pick<SyncedBlock, 'title' | 'lines'>): PageBlock[] {
  const blocks: PageBlock[] = []
  if (title) {
    blocks.push({
      type: 'paragraph',
      content: [{ type: 'text', text: title, styles: { bold: true } }],
    })
  }
  for (const line of lines) {
    const [label, rest] = splitLine(line)
    blocks.push({
      type: 'bulletListItem',
      content: label
        ? [
            { type: 'text', text: label, styles: { bold: true } },
            { type: 'text', text: rest, styles: {} },
          ]
        : line,
    })
  }
  return blocks.length ? blocks : [{ type: 'paragraph' }]
}

/** What one revision changed against the one before it, line by line. */
export function changedLines(
  revision: Pick<SyncedBlockRevision, 'title' | 'lines'>,
  before: Pick<SyncedBlockRevision, 'title' | 'lines'> | undefined,
): { removed: string[]; added: string[] } {
  const after = [revision.title, ...revision.lines].filter(Boolean)
  const previous = before ? [before.title, ...before.lines].filter(Boolean) : []
  return {
    removed: previous.filter((line) => !after.includes(line)),
    added: after.filter((line) => !previous.includes(line)),
  }
}
