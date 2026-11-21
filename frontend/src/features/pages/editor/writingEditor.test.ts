import { BlockNoteEditor } from '@blocknote/core'
import { describe, expect, it } from 'vitest'
import { pageSchema } from './schema'
import { answerContent, applyProposal, proposalBlocks, writingSnapshot } from './writingEditor'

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

  it('only turns known memory sources into citations, including grouped numbers', () => {
    expect(
      answerContent('March [1, 2]. Later [3].', [
        { number: 1, item_id: null, title: 'This page', level_rank: 10 },
        { number: 2, item_id: 'item', title: 'Note', level_rank: 10 },
      ]),
    ).toEqual(['March ', { type: 'memoryCitation', props: { itemId: 'item' } }, '. Later ', '.'])
  })

  it('transforms selected blocks and replaces the whole page through the editor', () => {
    const editor = BlockNoteEditor.create({
      schema: pageSchema,
      initialContent: [
        { id: 'before', content: 'Before' },
        { id: 'selection', content: 'Coordinator and owner' },
        { id: 'after', content: 'After' },
      ],
    })
    editor.setTextCursorPosition('selection', 'start')
    editor.transact((tr) => {
      const selection = tr.selection
      const Selection = selection.constructor as unknown as {
        create: (doc: typeof tr.doc, from: number, to: number) => typeof selection
      }
      tr.setSelection(Selection.create(tr.doc, selection.from, selection.from + 21))
    })
    const selected = writingSnapshot(editor)
    expect(selected.text).toBe('Coordinator and owner')
    applyProposal(
      editor,
      selected,
      proposalBlocks('table', '| Person | Role |\n| --- | --- |\n| Ada | Owner |'),
      true,
    )
    expect(editor.document.map((block) => block.type)).toEqual(['paragraph', 'table', 'paragraph'])
    expect(editor.document.at(0)?.id).toBe('before')
    expect(editor.document.at(-1)?.id).toBe('after')

    editor.setTextCursorPosition('before')
    const whole = writingSnapshot(editor)
    expect(whole.text).toBe('Before\nPerson\nRole\nAda\nOwner\nAfter')
    applyProposal(editor, whole, proposalBlocks('summarise', 'Ada owns this work.'), true)
    expect(writingSnapshot(editor).text).toBe('Ada owns this work.')
  })
})
