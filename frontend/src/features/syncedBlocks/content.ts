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

export interface LineChange {
  kind: 'removed' | 'added'
  text: string
}

/** The lines removed and added between two lists, in their order: an ordered diff over
 * the longest common sequence, so a move or a removed duplicate shows as a change. */
export function diffLines(before: string[], after: string[]): LineChange[] {
  // common(i, j): the longest common sequence of before[i:] and after[j:].
  const width = after.length + 1
  const table = new Array<number>((before.length + 1) * width).fill(0)
  const common = (i: number, j: number) => table[i * width + j] ?? 0
  for (let i = before.length - 1; i >= 0; i--) {
    for (let j = after.length - 1; j >= 0; j--) {
      table[i * width + j] =
        before[i] === after[j]
          ? common(i + 1, j + 1) + 1
          : Math.max(common(i + 1, j), common(i, j + 1))
    }
  }
  const changes: LineChange[] = []
  let i = 0
  let j = 0
  while (i < before.length || j < after.length) {
    if (i < before.length && j < after.length && before[i] === after[j]) {
      i++
      j++
    } else if (j >= after.length || (i < before.length && common(i + 1, j) >= common(i, j + 1))) {
      changes.push({ kind: 'removed', text: before[i++]! })
    } else {
      changes.push({ kind: 'added', text: after[j++]! })
    }
  }
  return changes
}

/** What one revision changed against the one before it: its title, then its lines. */
export function changedLines(
  revision: Pick<SyncedBlockRevision, 'title' | 'lines'>,
  before: Pick<SyncedBlockRevision, 'title' | 'lines'> | undefined,
): { title: LineChange[]; lines: LineChange[] } {
  return {
    title: diffLines(before?.title ? [before.title] : [], revision.title ? [revision.title] : []),
    lines: diffLines(before?.lines ?? [], revision.lines),
  }
}
