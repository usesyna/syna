import { createBlockSpec, insertOrUpdateBlockForSlashMenu } from '@blocknote/core'
import type { BlockNoteEditor } from '@blocknote/core'
import type { DefaultReactSuggestionItem } from '@blocknote/react'
import type { MultiColumnDictionary } from '@blocknote/xl-multi-column'

/*
 * Columns in the native app. The multi-column package is GPL, which the app stores do not go
 * well with: `vite build --mode app` puts this file in its place (vite.config.ts), so it exports
 * what columns.tsx and schema.ts import from there. The blocks are the same in the document: a
 * page written on one side opens on the other. There is no dropping a block beside another and
 * no dragging of widths, which are gestures of the mouse.
 */

/** A block that only lays out the blocks inside it, drawn as one element with the class `name`. */
function frame(name: string) {
  const dom = document.createElement('div')
  dom.className = name
  return dom
}

const column = createBlockSpec(
  {
    type: 'column',
    propSchema: { width: { default: 1 } },
    content: 'none',
    layoutOnly: true,
    placeable: 'namedOnly',
    children: { allow: 'blocks', exclude: ['columnList'] },
  },
  {
    experimental_keyboard: { emptyChildEnter: 'stay' },
    parse: (element) => (element.matches('.bn-block-column') ? {} : undefined),
    renderFrame: ({ props }) => {
      const dom = frame('bn-block-column')
      const grow = (width: number) => dom.style.setProperty('flex-grow', `${width}`)
      grow(props.width)
      return { dom, slot: dom, update: (next) => grow(next.props.width) }
    },
  },
)

const columnList = createBlockSpec(
  {
    type: 'columnList',
    propSchema: {},
    content: 'none',
    layoutOnly: true,
    children: { allow: ['column'], min: 2 },
  },
  {
    meta: { draggable: false },
    parse: (element) => (element.matches('.bn-block-column-list') ? {} : undefined),
    renderFrame: () => {
      const dom = frame('bn-block-column-list')
      dom.style.setProperty('display', 'flex')
      return { dom, slot: dom }
    },
  },
)

interface Extendable<Extended> {
  extend: (more: { blockSpecs: object }) => Extended
}

export function withMultiColumn<Extended>(schema: Extendable<Extended>): Extended {
  return schema.extend({ blockSpecs: { column: column(), columnList: columnList() } })
}

/** The drop line of the editor as it is: a block goes above or below another, not beside it. */
export const multiColumnDropCursor = {}

type AnyEditor = BlockNoteEditor<any, any, any> // eslint-disable-line @typescript-eslint/no-explicit-any

/** Two and three columns in the "/" menu, with the words of columnsDictionary. */
export function getMultiColumnSlashMenuItems(editor: AnyEditor): DefaultReactSuggestionItem[] {
  const words = (editor.dictionary as unknown as { multi_column: MultiColumnDictionary })
    .multi_column.slash_menu
  const item = (count: number, text: (typeof words)['two_columns']) => ({
    ...text,
    onItemClick: () => {
      const children = Array.from({ length: count }, () => ({
        type: 'column',
        children: [{ type: 'paragraph' }],
      }))
      insertOrUpdateBlockForSlashMenu(editor, { type: 'columnList', children } as never)
    },
  })
  return [item(2, words.two_columns), item(3, words.three_columns)]
}
