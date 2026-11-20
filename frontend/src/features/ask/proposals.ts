/** What a proposal of agent mode shows, worked out from what the server sent. */
import type { AskProposal, ProposalEdits } from './api'

/** The status to show: a pending proposal past its expiry reads as expired. */
export function proposalState(proposal: AskProposal, now = Date.now()): AskProposal['status'] {
  if (proposal.status === 'pending' && Date.parse(proposal.expires_at) <= now) return 'expired'
  return proposal.status
}

const string = (value: unknown): string | null =>
  typeof value === 'string' && value.trim() ? value : null

/** The Markdown a proposal writes, for its preview: a page, a note, a fact, a row, a message. */
export function proposedText(proposal: AskProposal): string | null {
  const args = proposal.arguments ?? {}
  const direct = string(args.markdown) ?? string(args.text) ?? string(args.body)
  if (direct) return direct
  const rows = Array.isArray(args.rows) ? (args.rows as Record<string, unknown>[]) : []
  return string(rows[0]?.body)
}

/** The titles of the rows a proposal adds, for its preview. */
export function proposedRows(proposal: AskProposal): string[] {
  const rows = proposal.arguments?.rows
  if (!Array.isArray(rows)) return []
  return (rows as Record<string, unknown>[]).map((row) => string(row.title) ?? '')
}

/** The first lines of a text, for a preview that stays short. */
export function firstLines(text: string, count = 6): { lines: string[]; more: boolean } {
  const lines = text.replace(/\r\n?/g, '\n').split('\n')
  while (lines.length && !lines[0]!.trim()) lines.shift()
  return { lines: lines.slice(0, count), more: lines.length > count }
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
