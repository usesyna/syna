import { blockToNode, inlineContentToNodes } from '@blocknote/core'
import type { Schemas } from '@/api/client'
import type { PageBlock, PageEditor } from './schema'

export type WritingAction = Schemas['WritingRequest']['action']
export type WritingSnapshot = ReturnType<typeof writingSnapshot>
type AnswerSource = Schemas['PageAnswerSource']
type InlineContent = Parameters<PageEditor['insertInlineContent']>[0]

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

export function applyProposal(
  editor: PageEditor,
  snapshot: WritingSnapshot,
  blocks: PageBlock[],
  replace: boolean,
) {
  editor.transact((tr) => {
    if (!replace) {
      if (snapshot.after) editor.insertBlocks(blocks, snapshot.after, 'after')
      return
    }
    if (snapshot.whole) {
      editor.replaceBlocks(editor.document, blocks)
      return
    }
    tr.setSelection(snapshot.selection)
    const schema = tr.doc.type.schema
    const nodes = blocks.map((block) => blockToNode(block, schema))
    const first = blocks[0]
    if (blocks.length === 1 && first?.type === 'paragraph' && typeof first.content === 'string') {
      tr.insertText(first.content)
      return
    }
    const content = schema.topNodeType.create(null, schema.nodes.blockGroup!.create(null, nodes))
    const edge = blocks.every((block) => block.type === 'paragraph') ? 3 : 1
    tr.replaceSelection(content.slice(edge, content.content.size - edge))
  })
}

/** Only the numbered memory sources become inline nodes when the answer is inserted. */
export function answerContent(text: string, sources: AnswerSource[]): InlineContent {
  const items = new Map(sources.map((source) => [source.number, source.item_id]))
  return text
    .split(/(\[\d+(?:, \d+)*\])/)
    .flatMap<Exclude<InlineContent, string>[number]>((part, index) =>
      index % 2 === 0
        ? part
          ? [part]
          : []
        : part
            .slice(1, -1)
            .split(', ')
            .flatMap((number) => {
              const itemId = items.get(Number(number))
              return itemId ? [{ type: 'memoryCitation', props: { itemId } }] : []
            }),
    )
}

export function insertAnswer(editor: PageEditor, position: number, content: InlineContent) {
  editor.transact((tr) => {
    const { parent } = tr.doc.resolve(position)
    if (parent.inlineContent && parent.type.name !== 'codeBlock') {
      const nodes = inlineContentToNodes(content, tr.doc.type.schema, parent.type.name)
      tr.insert(position, nodes)
    } else {
      const block = editor.getTextCursorPosition().block
      editor.insertBlocks([{ type: 'paragraph', content }], block, 'after')
    }
  })
}
