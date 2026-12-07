/** One row of a unified diff as the review shows it, with the line numbers of both sides. */
export type DiffRow =
  | { kind: 'context' | 'add' | 'del'; old: number | null; new: number | null; text: string }
  | { kind: 'gap'; lines: number }

const HUNK = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/

/**
 * Reads the unified diff the API returns for a file into rows. Lines left out
 * between hunks become a gap with their count; the file headers are dropped.
 */
export function parseDiff(diff: string): DiffRow[] {
  const rows: DiffRow[] = []
  let oldLine = 0
  let newLine = 0
  let started = false
  for (const raw of diff.split('\n')) {
    const hunk = HUNK.exec(raw)
    if (hunk) {
      const oldStart = Number(hunk[1])
      const newStart = Number(hunk[3])
      // Lines between the previous hunk (or the top of the file) and this one.
      const gap = started ? oldStart - oldLine : Math.max(oldStart - 1, 0)
      if (gap > 0) rows.push({ kind: 'gap', lines: gap })
      oldLine = oldStart === 0 ? 1 : oldStart
      newLine = newStart === 0 ? 1 : newStart
      started = true
      continue
    }
    if (!started || raw.startsWith('\\')) continue
    const sign = raw[0]
    const text = raw.slice(1)
    if (sign === '+') {
      rows.push({ kind: 'add', old: null, new: newLine++, text })
    } else if (sign === '-') {
      rows.push({ kind: 'del', old: oldLine++, new: null, text })
    } else if (sign === ' ') {
      rows.push({ kind: 'context', old: oldLine++, new: newLine++, text })
    }
  }
  return rows
}

/** The rows of a file shown whole, without a change: what the editor and an added file show. */
export function plainRows(content: string): DiffRow[] {
  const lines = content.endsWith('\n') ? content.slice(0, -1).split('\n') : content.split('\n')
  return lines.map((text, index) => ({ kind: 'context', old: index + 1, new: index + 1, text }))
}
