import type { Schemas } from '@/api/client'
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
  const next = editor.prosemirrorState.doc.type.schema.nodeFromJSON(snapshot)
  next.check()
  return next
}

export function applyProposal(editor: PageEditor, snapshot: Record<string, unknown>) {
  const next = checkedProposal(editor, snapshot)
  editor.transact((tr) => {
    tr.replaceWith(0, tr.doc.content.size, next.content)
  })
}

export function insertAnswer(editor: PageEditor, position: number, id: string) {
  editor.transact((tr) => {
    const cursor = tr.doc.resolve(position)
    for (let depth = cursor.depth; depth > 0; depth--) {
      const node = cursor.node(depth)
      if (node.type.name !== 'blockContainer') continue
      editor.insertBlocks([{ id, type: 'writingAnswer' }], node.attrs.id as string, 'after')
      return
    }
    editor.insertBlocks(
      [{ id, type: 'writingAnswer' }],
      editor.getTextCursorPosition().block,
      'after',
    )
  })
}
