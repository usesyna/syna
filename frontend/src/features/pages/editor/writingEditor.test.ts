import { BlockNoteEditor } from '@blocknote/core'
import { describe, expect, it } from 'vitest'
import { pageSchema } from './schema'
import { applyProposal, insertAnswer, proposalBlocks, writingSnapshot } from './writingEditor'

describe('writing proposals', () => {
  it('creates native lists, checklists and tables', () => {
    expect(proposalBlocks('list', '- First\n- Second')).toEqual([
      { type: 'bulletListItem', content: 'First' },
      { type: 'bulletListItem', content: 'Second' },
    ])
    expect(proposalBlocks('actions', '- [ ] Call Lucia by Friday')).toEqual([
      { type: 'checkListItem', content: 'Call Lucia by Friday' },
    ])
    expect(proposalBlocks('table', '| Item | Owner |\n| --- | --- |\n| Launch | Lucia |')).toEqual([
      {
        type: 'table',
        content: {
          type: 'tableContent',
          headerRows: 1,
          rows: [{ cells: ['Item', 'Owner'] }, { cells: ['Launch', 'Lucia'] }],
        },
      },
    ])
  })

  it('applies a whole-page plan while keeping the image and living block', () => {
    const editor = BlockNoteEditor.create({
      schema: pageSchema,
      initialContent: [
        { id: 'text', content: 'Before' },
        { id: 'image', type: 'image', props: { url: '/fixture.png', caption: 'Kept image' } },
        { id: 'living', type: 'livingBlock', children: [{ content: 'Generated elsewhere' }] },
      ],
    })
    editor.setTextCursorPosition('text', 'start')
    const snapshot = writingSnapshot(editor)
    expect(snapshot.text).toBe('Before')
    const json = snapshot.doc.toJSON()
    const body = json.content[0].content[0]
    body.content[0].content[0].text = 'Rewritten'
    applyProposal(editor, json)
    expect(editor.document.map((block) => block.id)).toEqual(['text', 'image', 'living'])
    expect(writingSnapshot(editor).text).toBe('Rewritten')
    expect(editor.getBlock('living')?.children).toHaveLength(1)
  })

  it('inserts an opaque answer block next to the cursor and keeps the original paragraph', () => {
    const editor = BlockNoteEditor.create({
      schema: pageSchema,
      initialContent: [{ id: 'original', content: 'Ordinary text' }],
    })
    editor.setTextCursorPosition('original', 'start')
    insertAnswer(editor, editor.prosemirrorState.selection.from, 'answer')
    expect(editor.document[0]?.id).toBe('original')
    expect(editor.document[1]).toMatchObject({ id: 'answer', type: 'writingAnswer' })
    expect(writingSnapshot(editor).text).toBe('Ordinary text')
  })
})
