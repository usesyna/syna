import { BlockNoteEditor } from '@blocknote/core'
import { describe, expect, it } from 'vitest'
import { prosemirrorToYDoc, yDocToProsemirrorJSON } from 'y-prosemirror'
import * as Y from 'yjs'
import { pageSchema } from './schema'
import {
  PAGE_FRAGMENT,
  checkedProposal,
  answerAnchor,
  proposalBlocks,
  proposalUpdate,
  writingSnapshot,
} from './writingEditor'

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
    const shared = prosemirrorToYDoc(snapshot.doc, PAGE_FRAGMENT)
    const update = proposalUpdate(editor, shared, json)
    expect(
      checkedProposal(editor, yDocToProsemirrorJSON(shared, PAGE_FRAGMENT)).eq(snapshot.doc),
    ).toBe(true)
    Y.applyUpdate(shared, update)
    const rewritten = checkedProposal(editor, yDocToProsemirrorJSON(shared, PAGE_FRAGMENT))
    expect(rewritten.textContent).toContain('Rewritten')
    const blocks = rewritten.firstChild!
    expect(Array.from({ length: blocks.childCount }, (_, i) => blocks.child(i).attrs.id)).toEqual([
      'text',
      'image',
      'living',
    ])
    expect(blocks.lastChild?.childCount).toBe(2)
  })

  it('rejects a preview with an empty column and accepts a retained paragraph', () => {
    const editor = BlockNoteEditor.create({ schema: pageSchema })
    const snapshot = editor.prosemirrorState.doc.toJSON()
    const block = snapshot.content[0].content[0]
    const column = { type: 'column', content: [block] }
    snapshot.content[0].content = [{ type: 'columnList', content: [column, { type: 'column' }] }]
    expect(() => checkedProposal(editor, snapshot)).toThrow()
    snapshot.content[0].content[0].content[1] = {
      type: 'column',
      content: [
        { type: 'blockContainer', attrs: { id: 'retained' }, content: [{ type: 'paragraph' }] },
      ],
    }
    expect(() => checkedProposal(editor, snapshot)).not.toThrow()
  })

  it('anchors a cited insertion at the selected block', () => {
    const editor = BlockNoteEditor.create({
      schema: pageSchema,
      initialContent: [
        {
          id: 'original',
          content: 'Ordinary text',
          children: [{ id: 'nested', content: 'Nested' }],
        },
      ],
    })
    editor.setTextCursorPosition('nested', 'start')
    expect(answerAnchor(editor, editor.prosemirrorState.selection.from)).toBe('nested')
  })

  it('stores an assigned checklist action with the person id used by meeting rules', () => {
    const editor = BlockNoteEditor.create({
      schema: pageSchema,
      initialContent: [{ type: 'checkListItem', content: 'Send minutes ' }],
    })
    editor.setTextCursorPosition(editor.document[0]!, 'end')
    editor.insertInlineContent([{ type: 'userMention', props: { userId: 'member-id' } }, ' '])
    expect(editor.prosemirrorState.doc.toJSON().content[0].content[0].content[0]).toMatchObject({
      type: 'checkListItem',
      content: expect.arrayContaining([{ type: 'userMention', attrs: { userId: 'member-id' } }]),
    })
  })
})
