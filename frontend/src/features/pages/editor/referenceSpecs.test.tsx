import { BlockNoteEditor } from '@blocknote/core'
import { withCollaboration } from '@blocknote/core/yjs'
import { BlockNoteView } from '@blocknote/mantine'
import { act, render, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { expect, it } from 'vitest'
import * as Y from 'yjs'
import { pageSchema } from './schema'
import { PAGE_FRAGMENT } from './writingEditor'

it.each([
  ['pageMention', 'pageId'],
  ['memoryCitation', 'itemId'],
])('renders and syncs formatting on a %s atom', async (kind, idAttr) => {
  const source = new Y.Doc()
  const group = new Y.XmlElement('blockGroup')
  source.getXmlFragment(PAGE_FRAGMENT).insert(0, [group])
  const block = new Y.XmlElement('blockContainer')
  group.insert(0, [block])
  block.setAttribute('id', 'host')
  const paragraph = new Y.XmlElement('paragraph')
  block.insert(0, [paragraph])
  const atom = new Y.XmlElement<{ [key: string]: string | { type: string }[] }>(kind)
  // Yjs types insert() for string attributes even though elements can hold arrays.
  paragraph.insert(0, [atom as Y.XmlElement])
  const marks = ['bold', 'italic', 'strike', 'code'].map((type) => ({ type }))
  atom.setAttribute(idAttr, 'before')
  atom.setAttribute('marks', marks)

  const doc = new Y.Doc()
  Y.applyUpdate(doc, Y.encodeStateAsUpdate(source))
  doc.on('update', (update: Uint8Array) => Y.applyUpdate(source, update))
  const editor = BlockNoteEditor.create(
    withCollaboration({
      schema: pageSchema,
      collaboration: {
        fragment: doc.getXmlFragment(PAGE_FRAGMENT),
        user: { name: 'Ada', color: '#000' },
      },
    }),
  )
  const view = render(
    <MemoryRouter>
      <BlockNoteView editor={editor} formattingToolbar={false} />
    </MemoryRouter>,
  )
  try {
    await waitFor(() => {
      for (const tag of ['strong', 'em', 's', 'code']) {
        expect(view.container.querySelector(`.syna-reference ${tag}`)).toBeInTheDocument()
      }
    })
    act(() => {
      editor.transact((tr) => {
        tr.doc.descendants((node, pos) => {
          if (node.type.name === kind)
            tr.setNodeMarkup(pos, undefined, { ...node.attrs, [idAttr]: 'after' })
        })
      })
    })
    expect(atom.getAttribute(idAttr)).toBe('after')
    expect(atom.getAttribute('marks')).toEqual(marks)
  } finally {
    view.unmount()
    doc.destroy()
    source.destroy()
  }
})
