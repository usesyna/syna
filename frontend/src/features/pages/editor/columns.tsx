import { insertOrUpdateBlockForSlashMenu } from '@blocknote/core'
import { SideMenuExtension } from '@blocknote/core/extensions'
import type { DropCursorOptions } from '@blocknote/core/extensions'
import { useBlockNoteEditor, useExtensionState } from '@blocknote/react'
import type { DefaultReactSuggestionItem } from '@blocknote/react'
import { getMultiColumnSlashMenuItems, multiColumnDropCursor } from '@blocknote/xl-multi-column'
import type { MultiColumnDictionary } from '@blocknote/xl-multi-column'
import type { TFunction } from 'i18next'
import { Columns2, Columns3, Columns4 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import i18n from '@/i18n'
import { columnListOf } from './blocks'
import type { BlockLike } from './blocks'
import type { PageEditor } from './schema'

/*
 * Columns come from the editor's multi-column package: dropping a block at the
 * left or right edge of another puts them side by side, and the "/" menu
 * inserts two or three empty columns. The server reads them as layout only
 * (backend pages/document.py, "Columns").
 */

/** The drop line, in the focus colour of the theme; it turns vertical at the edge of a block. */
export const pageDropCursor: DropCursorOptions = {
  ...multiColumnDropCursor,
  width: 3,
  color: 'var(--color-focus)',
}

/** The strings the package reads from the editor's dictionary, in the language of the page. */
export function columnsDictionary(t: TFunction<'pages'>, group: string): MultiColumnDictionary {
  const aliases = ['columns', 'column', 'split', 'layout', 'side', 'colonne', 'colonna', 'dividi']
  return {
    slash_menu: {
      two_columns: {
        title: t('editor.columns.two'),
        subtext: t('editor.columns.twoHelp'),
        aliases,
        group,
      },
      three_columns: {
        title: t('editor.columns.three'),
        subtext: t('editor.columns.threeHelp'),
        aliases,
        group,
      },
    },
  }
}

const ICONS = [Columns2, Columns3]

/** The "/" items of the package, drawn with the icons of the menu, at the end of their group. */
export function withColumnItems(
  items: DefaultReactSuggestionItem[],
  editor: PageEditor,
): DefaultReactSuggestionItem[] {
  const columns = getMultiColumnSlashMenuItems(editor).map((item, index) => {
    const Icon = ICONS[index] ?? Columns2
    return { ...item, icon: <Icon size={18} aria-hidden /> }
  })
  const group = columns[0]?.group
  const t = i18n.getFixedT(null, 'pages')
  for (const count of [4, 5] as const) {
    columns.push({
      title: t(`editor.columns.${count}`),
      subtext: t(`editor.columns.${count}Help`),
      aliases: columns[0]?.aliases,
      group,
      icon: <Columns4 size={18} aria-hidden />,
      onItemClick: () => {
        insertOrUpdateBlockForSlashMenu(editor, {
          type: 'columnList',
          children: Array.from({ length: count }, () => ({
            type: 'column',
            children: [{ type: 'paragraph' }],
          })),
        } as never)
      },
    })
  }
  const last = items.findLastIndex((item) => item.group === group)
  const at = last === -1 ? items.length : last + 1
  return [...items.slice(0, at), ...columns, ...items.slice(at)]
}

/** The column list the text cursor of a focused editor is in, if any. */
function focusedColumnList(editor: PageEditor): string | null {
  if (!editor.isFocused()) return null
  try {
    const { block } = editor.getTextCursorPosition()
    return columnListOf(block.id, (id) => editor.getParentBlock(id) as BlockLike | undefined)
  } catch {
    // A selection that is not in text, such as a selected image.
    return null
  }
}

// Keys that move the text cursor rather than write.
const MOVING_KEYS = new Set([
  'ArrowUp',
  'ArrowDown',
  'ArrowLeft',
  'ArrowRight',
  'Home',
  'End',
  'PageUp',
  'PageDown',
  'Tab',
])

type Widths = Record<string, number>

/** The width of each column of a column list, by column id. */
function widthsOf(editor: PageEditor, columnListId: string): Widths | null {
  const list = editor.getBlock(columnListId) as BlockLike | undefined
  if (list?.type !== 'columnList') return null
  return Object.fromEntries(
    list.children.map((column) => {
      const width = Number((column as { props?: { width?: unknown } }).props?.width ?? 1)
      return [column.id, width]
    }),
  )
}

function setWidths(editor: PageEditor, widths: Widths) {
  for (const [id, width] of Object.entries(widths)) {
    if (editor.getBlock(id)) editor.updateBlock(id, { props: { width } } as never)
  }
}

/**
 * Makes a resize one step of undo. The package writes widths outside the
 * history while the divider moves; once it is let go, the widths go back to
 * where they started (outside the history) and forward again as one change.
 */
function useUndoableResize(editor: PageEditor) {
  useEffect(() => {
    const dom = editor.domElement
    if (!dom) return
    let started: { list: string; widths: Widths } | null = null
    const onDown = (event: MouseEvent) => {
      const border = dom.querySelector('.bn-column-resize-border')
      const list = border?.parentElement?.getAttribute('data-id')
      const target = event.target instanceof Element ? event.target : null
      if (event.button !== 0 || !list || target?.closest('.bn-side-menu')) return
      const widths = widthsOf(editor, list)
      started = widths ? { list, widths } : null
    }
    const onUp = () => {
      if (!started) return
      const { list, widths: before } = started
      started = null
      const after = widthsOf(editor, list)
      if (!after || Object.entries(before).every(([id, width]) => after[id] === width)) return
      editor.transact((tr) => {
        tr.setMeta('addToHistory', false)
        setWidths(editor, before)
      })
      editor.transact(() => setWidths(editor, after))
    }
    dom.addEventListener('mousedown', onDown, true)
    window.addEventListener('mouseup', onUp)
    return () => {
      dom.removeEventListener('mousedown', onDown, true)
      window.removeEventListener('mouseup', onUp)
    }
  }, [editor])
}

/** Whether a block is what an emptied column is left holding: one empty paragraph. */
export function isEmptiedColumn(column: BlockLike | undefined): boolean {
  if (column?.type !== 'column' || column.children.length !== 1) return false
  const [only] = column.children as (BlockLike & { content?: unknown })[]
  return (
    only?.type === 'paragraph' &&
    Array.isArray(only.content) &&
    only.content.length === 0 &&
    only.children.length === 0
  )
}

/**
 * Removes the column a block was dragged out of when nothing is left in it, as
 * dropping at the edge of a block already does: a single remaining column then
 * dissolves into ordinary blocks. Columns left empty on purpose (from the "/"
 * menu) stay.
 */
function useEmptiedColumnsRemoved(editor: PageEditor) {
  const hovered = useExtensionState(SideMenuExtension, {
    editor,
    selector: (state) => state?.block?.id,
  }) as string | undefined
  const hoveredRef = useRef(hovered)
  useEffect(() => {
    hoveredRef.current = hovered
  }, [hovered])

  useEffect(() => {
    // The column list a block is dragged out of, and its columns that were empty already.
    let source: { list: string; empty: Set<string> } | null = null
    const onDragStart = (event: DragEvent) => {
      source = null
      const target = event.target instanceof Element ? event.target : null
      const dragged = hoveredRef.current
      if (!target?.closest('.bn-side-menu') || !dragged) return
      const list = columnListOf(dragged, (id) => editor.getParentBlock(id) as BlockLike | undefined)
      const block = list ? (editor.getBlock(list) as BlockLike | undefined) : undefined
      if (!list || !block) return
      source = {
        list,
        empty: new Set(block.children.filter(isEmptiedColumn).map((column) => column.id)),
      }
    }
    const onDrop = () => {
      const from = source
      source = null
      if (!from) return
      // After the editor has moved the block.
      setTimeout(() => {
        const list = editor.getBlock(from.list) as BlockLike | undefined
        const emptied = (list?.children ?? []).filter(
          (column) => isEmptiedColumn(column) && !from.empty.has(column.id),
        )
        if (emptied.length === 0) return
        try {
          editor.removeBlocks(emptied.map((column) => column.id))
        } catch {
          // The document changed meanwhile: nothing to tidy.
        }
      }, 0)
    }
    document.addEventListener('dragstart', onDragStart)
    document.addEventListener('drop', onDrop)
    return () => {
      document.removeEventListener('dragstart', onDragStart)
      document.removeEventListener('drop', onDrop)
    }
  }, [editor])
}

/**
 * Shows the dividers of the columns the text cursor is in while a person
 * moves through the page with the keyboard, as hovering does with the mouse.
 * Typing or clicking hides them again. A stylesheet, not a class on the block:
 * the editor owns the DOM of the document. Also makes resizes undoable and
 * removes columns emptied by a drag.
 */
export function ColumnsInEditor() {
  const editor = useBlockNoteEditor() as unknown as PageEditor
  const [columnList, setColumnList] = useState<string | null>(null)
  useUndoableResize(editor)
  useEmptiedColumnsRemoved(editor)

  useEffect(() => {
    let moving = false
    const update = () => setColumnList(moving ? focusedColumnList(editor) : null)
    const onKey = (event: KeyboardEvent) => {
      moving = MOVING_KEYS.has(event.key)
      update()
    }
    const onPointer = () => {
      moving = false
      update()
    }
    // Focus has not left yet while focusout runs.
    const afterBlur = () => requestAnimationFrame(update)
    const unsubscribe = editor.onSelectionChange(update)
    const dom = editor.domElement
    dom?.addEventListener('keydown', onKey)
    dom?.addEventListener('pointerdown', onPointer)
    dom?.addEventListener('focusout', afterBlur)
    return () => {
      unsubscribe?.()
      dom?.removeEventListener('keydown', onKey)
      dom?.removeEventListener('pointerdown', onPointer)
      dom?.removeEventListener('focusout', afterBlur)
    }
  }, [editor])

  if (!columnList) return null
  return (
    <style>{`.syna-editor .bn-editor[contenteditable='true'] [data-id="${CSS.escape(columnList)}"] > .bn-block-column:not(:last-child)::after { background: var(--color-border-strong); }`}</style>
  )
}
