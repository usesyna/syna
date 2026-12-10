import { BlockNoteEditor } from '@blocknote/core'
import { describe, expect, it } from 'vitest'
import {
  prosemirrorToYDoc,
  yDocToProsemirrorJSON,
  yXmlFragmentToProseMirrorRootNode,
} from 'y-prosemirror'
import * as Y from 'yjs'
import { pageExtensions, pageSchema } from './schema'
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

  it('keeps the text of a passage anchored under a hashed mark key and proposes against it', () => {
    const editor = BlockNoteEditor.create({ schema: pageSchema, extensions: pageExtensions })
    const schema = editor.prosemirrorState.doc.type.schema
    const threadId = '11111111-1111-1111-1111-111111111111'
    const shared = new Y.Doc()
    const group = new Y.XmlElement('blockGroup')
    const container = new Y.XmlElement('blockContainer')
    container.setAttribute('id', 'b1')
    const paragraph = new Y.XmlElement('paragraph')
    const text = new Y.XmlText()
    // The key the server writes for an anchor (hashOfJSON of the mark).
    text.insert(0, 'Due Friday')
    text.format(4, 6, { 'commentAnchor--K+83UaX5': { threadId } })
    paragraph.insert(0, [text])
    container.insert(0, [paragraph])
    group.insert(0, [container])
    shared.getXmlFragment(PAGE_FRAGMENT).insert(0, [group])

    const root = yXmlFragmentToProseMirrorRootNode(shared.getXmlFragment(PAGE_FRAGMENT), schema)
    expect(root.textContent).toBe('Due Friday')
    const marked: string[] = []
    root.descendants((node) => {
      if (node.marks.some((mark) => mark.type.name === 'commentAnchor')) marked.push(node.text!)
    })
    expect(marked).toEqual(['Friday'])
    // The snapshot the server proposes against carries the hashed name as the mark type.
    const proposal = root.toJSON()
    const run = proposal.content[0].content[0].content[0].content[1]
    run.marks[0].type = 'commentAnchor--K+83UaX5'
    expect(() => checkedProposal(editor, proposal)).not.toThrow()
  })
})
