import { updateYFragment } from 'y-prosemirror'
import * as Y from 'yjs'
import type { Schemas } from '@/api/client'
import { withPlainAnchors } from '@/features/comments/anchor'
import type { PageBlock, PageEditor } from './schema'

export type WritingAction = Schemas['WritingRequest']['action']
export type WritingSnapshot = ReturnType<typeof writingSnapshot>

export function writingSnapshot(editor: PageEditor) {
  const { doc, selection } = editor.prosemirrorState
  const whole = selection.empty
  const from = whole ? 0 : selection.from
  const to = whole ? doc.content.size : selection.to
  const lines: string[] = []
  doc.nodesBetween(from, to, (node, pos) => {
    if (node.firstChild?.type.name === 'livingBlock') return false
    if (!node.isTextblock) return
    const start = Math.max(0, from - pos - 1)
    const end = Math.min(node.content.size, to - pos - 1)
    if (start < end)
      lines.push(
        node.textBetween(start, end, '', (leaf) => (leaf.type.name === 'hardBreak' ? '\n' : '')),
      )
    return false
  })
  return {
    doc,
    selection,
    whole,
    text: lines.join('\n').trim(),
    after: whole ? editor.document.at(-1) : editor.getSelection()?.blocks.at(-1),
    anchor: selection.to,
  }
}

export function proposalBlocks(action: WritingAction, text: string): PageBlock[] {
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
  if (action === 'table') {
    const rows = lines
      .filter((line) => line.includes('|'))
      .map((line) =>
        line
          .replace(/^\||\|$/g, '')
          .split(/(?<!\\)\|/)
          .map((cell) => cell.trim().replaceAll('\\|', '|')),
      )
      .filter((row) => !row.every((cell) => /^:?-+:?$/.test(cell)))
    const columns = rows[0]?.length ?? 0
    if (columns && rows.length > 0) {
      return [
        {
          type: 'table',
          content: {
            type: 'tableContent',
            headerRows: 1,
            rows: rows.map((row) => ({
              cells: Array.from({ length: columns }, (_, index) => row[index] ?? ''),
            })),
          },
        },
      ]
    }
  }
  if (action === 'list' || action === 'checklist' || action === 'actions') {
    return lines.map((line) => ({
      type: action === 'list' ? 'bulletListItem' : 'checkListItem',
      content: line.replace(/^(?:[-*+] |\d+[.)] )(?:\[[ xX]\] )?/, ''),
    }))
  }
  return lines.map((line) => ({ type: 'paragraph', content: line }))
}

export function checkedProposal(editor: PageEditor, snapshot: Record<string, unknown>) {
  const next = editor.prosemirrorState.doc.type.schema.nodeFromJSON(withPlainAnchors(snapshot))
  next.check()
  return next
}

// The XML fragment of the document read by the page server.
export const PAGE_FRAGMENT = 'document-store'

export function proposalUpdate(editor: PageEditor, doc: Y.Doc, snapshot: Record<string, unknown>) {
  const next = checkedProposal(editor, snapshot)
  const draft = new Y.Doc()
  try {
    Y.applyUpdate(draft, Y.encodeStateAsUpdate(doc))
    updateYFragment(draft, draft.getXmlFragment(PAGE_FRAGMENT), next, {
      mapping: new Map(),
      isOMark: new Map(),
    })
    return Y.encodeStateAsUpdate(draft, Y.encodeStateVector(doc))
  } finally {
    draft.destroy()
  }
}

export function answerAnchor(editor: PageEditor, position: number): string {
  const cursor = editor.prosemirrorState.doc.resolve(position)
  for (let depth = cursor.depth; depth > 0; depth--) {
    const node = cursor.node(depth)
    if (node.type.name === 'blockContainer') return node.attrs.id as string
  }
  return editor.getTextCursorPosition().block.id
}
