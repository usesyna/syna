import { BlockNoteEditor, BlockNoteSchema } from '@blocknote/core'
import { en } from '@blocknote/core/locales'
import * as packaged from '@blocknote/xl-multi-column'
import { beforeAll, describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import * as own from './appColumns'
import { columnsDictionary } from './columns'

beforeAll(async () => {
  await i18n.changeLanguage('en')
})

const group = en.slash_menu.paragraph.group

function editorWith(columns: Pick<typeof packaged, 'withMultiColumn'>, initialContent?: never) {
  return BlockNoteEditor.create({
    schema: columns.withMultiColumn(BlockNoteSchema.create()),
    dictionary: { ...en, multi_column: columnsDictionary(i18n.getFixedT('en', 'pages'), group) },
    initialContent,
  })
}
const ofApp = (content?: never) => editorWith(own as unknown as typeof packaged, content)

const text = (id: string) => ({ id, type: 'paragraph', content: id })
const PAGE = [
  {
    id: 'list',
    type: 'columnList',
    children: [
      { id: 'left', type: 'column', props: { width: 1.5 }, children: [text('a'), text('b')] },
      { id: 'right', type: 'column', props: { width: 0.5 }, children: [text('c')] },
    ],
  },
] as never

describe('columns of the app', () => {
  it('are the same nodes in the document as those of the browser', () => {
    const nodes = [editorWith(packaged), ofApp()].map(({ pmSchema }) =>
      ['column', 'columnList'].map((name) => {
        const { spec } = pmSchema.nodes[name]!
        const attributes = Object.entries(spec.attrs ?? {}).map(([key, value]) => [
          key,
          (value as { default?: unknown }).default,
        ])
        return { name, content: spec.content, group: spec.group, attributes }
      }),
    )
    expect(nodes[1]).toEqual(nodes[0])
  })

  it('read and write a page with columns as the browser does', () => {
    const [browser, app] = [editorWith(packaged, PAGE), ofApp(PAGE)]
    expect(app.document).toEqual(browser.document)
    expect(app.prosemirrorState.doc.toJSON()).toEqual(browser.prosemirrorState.doc.toJSON())
  })

  it('come from the "/" menu, two or three', () => {
    const editor = ofApp()
    const items = own.getMultiColumnSlashMenuItems(editor)
    expect(items.map((item) => item.title)).toEqual(['2 columns', '3 columns'])
    editor.setTextCursorPosition(editor.document[0]!.id)
    items[1]!.onItemClick()
    const list = editor.document.find((block) => (block.type as string) === 'columnList')
    expect(list?.children).toHaveLength(3)
  })
})
