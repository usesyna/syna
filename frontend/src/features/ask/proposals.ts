/** What a proposal of agent mode shows, worked out from what the server sent. */
import type { AskProposal, ProposalEdits } from './api'

/** The status to show: a pending proposal past its expiry reads as expired. */
export function proposalState(proposal: AskProposal, now = Date.now()): AskProposal['status'] {
  if (proposal.status === 'pending' && Date.parse(proposal.expires_at) <= now) return 'expired'
  return proposal.status
}

const string = (value: unknown): string | null =>
  typeof value === 'string' && value.trim() ? value : null

const number = (value: unknown): number | null =>
  typeof value === 'number' && Number.isFinite(value) ? value : null

const records = (value: unknown): Record<string, unknown>[] =>
  Array.isArray(value)
    ? value.filter((item): item is Record<string, unknown> => !!item && typeof item === 'object')
    : []

/** The Markdown a proposal writes, for its preview: a page, a note, a fact, a message. */
export function proposedText(proposal: AskProposal): string | null {
  const args = proposal.arguments ?? {}
  return string(args.markdown) ?? string(args.text) ?? string(args.body)
}

/** The emoji a new page takes, if the proposal gives one. */
export function proposedIcon(proposal: AskProposal): string | null {
  return string(proposal.arguments?.icon)
}

/** The names of what a change of rows gives by id, as the preview has them: a property by its
 * id, a value by `<property>:<value>`, so that the same text elsewhere stays as it is. */
type Names = ReadonlyMap<string, string>

function namesOf(proposal: AskProposal): Names {
  const preview = proposal.preview
  return new Map([
    ...Object.entries(preview?.names ?? {}),
    ...(preview?.linked ?? []).map((item): [string, string] => [item.value, item.name ?? '']),
  ])
}

/** A value a row or a change sets, as one line of text; null when it empties the value. */
export function valueText(
  value: unknown,
  name?: (text: string) => string | undefined,
): string | null {
  if (value === null || value === undefined) return null
  if (typeof value === 'string') return value.trim() ? name?.(value) || value : null
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  if (Array.isArray(value)) {
    const items = value
      .map((item) => valueText(item, name))
      .filter((item): item is string => item !== null)
    return items.length ? items.join(', ') : null
  }
  if (typeof value === 'object') {
    const range = value as Record<string, unknown>
    if ('start' in range) {
      const start = valueText(range.start)
      const end = valueText(range.end)
      return end ? `${start ?? ''} → ${end}` : start
    }
    return JSON.stringify(value)
  }
  return String(value)
}

/** The values a row sets, by the property id or name the proposal gives, in its order. */
function valuesOf(values: unknown, names: Names): Array<[string, string | null]> {
  if (!values || typeof values !== 'object' || Array.isArray(values)) return []
  return Object.entries(values as Record<string, unknown>).map(([key, value]) => [
    names.get(key) ?? key,
    valueText(value, (text) => names.get(`${key}:${text}`)),
  ])
}

export interface ProposedRow {
  title: string | null
  values: Array<[string, string | null]>
  body: string | null
}

/** Every row a proposal adds, whole: its title, every value it sets and its body. */
export function proposedRows(proposal: AskProposal): ProposedRow[] {
  const names = namesOf(proposal)
  return records(proposal.arguments?.rows).map((row) => ({
    title: string(row.title),
    values: valuesOf(row.values, names),
    body: string(row.body),
  }))
}

/** Every row `update_rows` changes: the title it has, or the new one, and the values set. */
export function changedRows(proposal: AskProposal): ProposedRow[] {
  const names = namesOf(proposal)
  const titles = new Map((proposal.preview?.rows ?? []).map((row) => [row.id, row.name]))
  return records(proposal.arguments?.rows).map((row) => {
    const title = titles.get(String(row.row_id)) ?? null
    const next = string(row.title)
    return {
      title: next && next !== title ? `${title ?? ''} → ${next}` : title,
      values: valuesOf(row.values, names),
      body: null,
    }
  })
}

export type RowChange =
  | { kind: 'title'; before: string | null; after: string }
  | { kind: 'value'; key: string; after: string | null }

/** What `update_row` changes: its title, from the one it has (an empty one clears it; none
 * given leaves it), and every value it sets. */
export function rowChanges(proposal: AskProposal): RowChange[] {
  const args = proposal.arguments ?? {}
  const changes: RowChange[] = []
  if (typeof args.title === 'string') {
    const before = proposal.preview?.target?.title ?? null
    changes.push({ kind: 'title', before, after: args.title })
  }
  for (const [key, after] of valuesOf(args.values, namesOf(proposal)))
    changes.push({ kind: 'value', key, after })
  return changes
}

/** Where an element sits or points: an element (its id or ref), or a point `(x, y)`. */
function place(value: unknown): string | null {
  if (typeof value === 'string') return value.trim() || null
  if (value && typeof value === 'object') {
    const { x, y } = value as Record<string, unknown>
    if (number(x) !== null && number(y) !== null) return `(${x as number}, ${y as number})`
  }
  return null
}

export interface DrawnElement {
  kind: string
  ref: string | null
  text: string | null
  at: string | null
  size: string | null
  from: string | null
  to: string | null
  fill: string | null
  stroke: string | null
  textSize: string | null
  frame: string | null
  contains: string[]
}

/** Every element `add_whiteboard_elements` draws, with everything the proposal sets on it. */
export function drawnElements(proposal: AskProposal): DrawnElement[] {
  return records(proposal.arguments?.elements).map((element) => {
    const size = [number(element.width), number(element.height)].filter((n) => n !== null)
    return {
      kind: string(element.kind) ?? 'element',
      ref: string(element.ref),
      text: string(element.text),
      at: place({ x: element.x, y: element.y }),
      size: size.length ? size.join(' × ') : null,
      from: place(element.from),
      to: place(element.to),
      fill: string(element.fill),
      stroke: string(element.stroke),
      textSize: string(element.text_size),
      frame: string(element.frame),
      contains: Array.isArray(element.contains)
        ? element.contains.map((item) => string(item)).filter((item) => item !== null)
        : [],
    }
  })
}

export interface ProposedDiagram {
  nodes: Array<{ id: string; label: string; kind: string; color: string | null }>
  edges: Array<{ from: string; to: string; label: string | null }>
  direction: 'down' | 'right'
  at: string | null
  nextTo: string | null
}

/** The diagram `add_whiteboard_diagram` lays out: every node and every connection, by label. */
export function proposedDiagram(proposal: AskProposal): ProposedDiagram | null {
  const args = proposal.arguments ?? {}
  const nodes = records(args.nodes).map((node) => {
    const id = string(node.id) ?? ''
    return {
      id,
      label: string(node.label) ?? id,
      kind: string(node.kind) ?? 'rectangle',
      color: string(node.color),
    }
  })
  if (!nodes.length) return null
  const labels = new Map(nodes.map((node) => [node.id, node.label]))
  const named = (id: string) => labels.get(id) ?? id
  return {
    nodes,
    edges: records(args.edges).map((edge) => ({
      from: named(string(edge.from) ?? string(edge.from_) ?? ''),
      to: named(string(edge.to) ?? ''),
      label: string(edge.label),
    })),
    direction: args.direction === 'right' ? 'right' : 'down',
    at: place(args.at),
    nextTo: string(args.next_to),
  }
}

/** The lines of a text, without the blank lines it starts with. */
export function textLines(text: string): string[] {
  const lines = text.replace(/\r\n?/g, '\n').split('\n')
  while (lines.length && !lines[0]!.trim()) lines.shift()
  return lines
}

/** The first lines of a text, for a preview that opens short; `total` counts them all. */
export function firstLines(
  text: string,
  count = 6,
): { lines: string[]; more: boolean; total: number } {
  const lines = textLines(text)
  return { lines: lines.slice(0, count), more: lines.length > count, total: lines.length }
}

/** The page as `update_page` would leave it: replaced, or with the text added at its end. */
export function updatedMarkdown(proposal: AskProposal): string {
  const current = proposal.preview?.current_markdown ?? ''
  const next = string(proposal.arguments?.markdown) ?? ''
  if (proposal.arguments?.mode === 'append') return current ? `${current}\n\n${next}` : next
  return next
}

export type DiffLine = { kind: 'same' | 'added' | 'removed'; text: string }

// Past this size a diff is not worth working out line by line: everything is replaced.
const DIFF_LIMIT = 2000

/** A line diff of two texts, by their longest common sequence of lines. */
export function lineDiff(before: string, after: string): DiffLine[] {
  const a = before ? before.replace(/\r\n?/g, '\n').split('\n') : []
  const b = after ? after.replace(/\r\n?/g, '\n').split('\n') : []
  if (a.length * b.length > DIFF_LIMIT * DIFF_LIMIT) {
    return [
      ...a.map((text) => ({ kind: 'removed' as const, text })),
      ...b.map((text) => ({ kind: 'added' as const, text })),
    ]
  }
  // common[i][j]: the longest common sequence of a[i:] and b[j:].
  const common = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0))
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      common[i]![j] =
        a[i] === b[j]
          ? common[i + 1]![j + 1]! + 1
          : Math.max(common[i + 1]![j]!, common[i]![j + 1]!)
    }
  }
  const lines: DiffLine[] = []
  let i = 0
  let j = 0
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      lines.push({ kind: 'same', text: a[i]! })
      i++
      j++
    } else if (common[i + 1]![j]! >= common[i]![j + 1]!) {
      lines.push({ kind: 'removed', text: a[i++]! })
    } else {
      lines.push({ kind: 'added', text: b[j++]! })
    }
  }
  while (i < a.length) lines.push({ kind: 'removed', text: a[i++]! })
  while (j < b.length) lines.push({ kind: 'added', text: b[j++]! })
  return lines
}

export type DiffRow = DiffLine | { kind: 'skipped'; count: number }

/** The changed lines with a little context; long unchanged stretches fold into a count. */
export function diffHunks(lines: DiffLine[], context = 2): DiffRow[] {
  const near = lines.map((_line, index) =>
    lines
      .slice(Math.max(0, index - context), index + context + 1)
      .some((other) => other.kind !== 'same'),
  )
  const rows: DiffRow[] = []
  let skipped = 0
  lines.forEach((line, index) => {
    if (line.kind === 'same' && !near[index]) {
      skipped++
      return
    }
    if (skipped) rows.push({ kind: 'skipped', count: skipped })
    skipped = 0
    rows.push(line)
  })
  if (skipped) rows.push({ kind: 'skipped', count: skipped })
  return rows
}

const ADDRESS = /^syna:\/\/(page|whiteboard|memory|database)\/([0-9a-f-]{36})/i

function find(value: unknown, key: string): unknown {
  if (Array.isArray(value)) {
    for (const item of value) {
      const found = find(item, key)
      if (found !== undefined) return found
    }
    return undefined
  }
  if (value && typeof value === 'object') {
    const record = value as Record<string, unknown>
    if (record[key] !== undefined && record[key] !== null) return record[key]
    for (const inner of Object.values(record)) {
      const found = find(inner, key)
      if (found !== undefined) return found
    }
  }
  return undefined
}

export type ResultLink =
  | { kind: 'item'; href: string }
  | { kind: 'conversation'; conversationId: string; messageId?: string }

/** Where what an applied proposal wrote opens: its page, whiteboard, item or message. */
export function resultLink(proposal: AskProposal): ResultLink | null {
  const result = proposal.result
  if (proposal.status !== 'applied' || !result || proposal.tool.startsWith('trash_')) return null
  const uri = find(result, 'uri')
  const match = typeof uri === 'string' ? ADDRESS.exec(uri) : null
  if (match) {
    const [, kind, id] = match
    const base = kind === 'whiteboard' ? 'whiteboards' : kind === 'memory' ? 'memory' : 'pages'
    return { kind: 'item', href: `/${base}/${id}` }
  }
  const conversationId = find(result, 'conversation_id')
  if (typeof conversationId === 'string') {
    const message = find(result, 'message')
    const messageId =
      message && typeof message === 'object'
        ? string((message as Record<string, unknown>).id)
        : null
    return { kind: 'conversation', conversationId, messageId: messageId ?? undefined }
  }
  return null
}

export interface ProposalDraft {
  title: string
  projectId: string
  levelRank: number | null
}

/** What the person may change, as the proposal now has it. */
export function draftOf(proposal: AskProposal): ProposalDraft {
  const args = proposal.arguments ?? {}
  return {
    title: string(args.title) ?? proposal.preview?.title ?? '',
    projectId: string(args.project_id) ?? proposal.preview?.project?.id ?? '',
    levelRank:
      typeof args.level_rank === 'number'
        ? args.level_rank
        : (proposal.preview?.level?.rank ?? null),
  }
}

/** The changes of a draft, only those the proposal allows and that differ; null for none. */
export function editsOf(proposal: AskProposal, draft: ProposalDraft): ProposalEdits | null {
  const now = draftOf(proposal)
  const edits: ProposalEdits = {}
  const title = draft.title.trim()
  if (proposal.editable.includes('title') && title && title !== now.title) edits.title = title
  if (proposal.editable.includes('project') && draft.projectId && draft.projectId !== now.projectId)
    edits.project_id = draft.projectId
  if (
    proposal.editable.includes('level') &&
    draft.levelRank !== null &&
    draft.levelRank !== now.levelRank
  )
    edits.level_rank = draft.levelRank
  return Object.keys(edits).length ? edits : null
}

/** The proposal with the changes it was confirmed with, as the server stored them. */
export function withEdits(proposal: AskProposal, edits: ProposalEdits | null): AskProposal {
  if (!edits) return proposal
  const args = { ...(proposal.arguments ?? {}) }
  if (edits.title) args.title = edits.title
  if (edits.project_id) {
    args.project_id = edits.project_id
    if ('parent_id' in args) args.parent_id = null
  }
  if (edits.level_rank !== undefined && edits.level_rank !== null)
    args.level_rank = edits.level_rank
  return { ...proposal, arguments: args }
}
