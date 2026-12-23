/*
 * Tabs in a page: a `tabs` block holds `tab` blocks, each with a title and the blocks it shows.
 * Every tab stays in the document; the strip hides the ones not chosen, for this reader only.
 */
import { createExtension } from '@blocknote/core'
import { createReactBlockSpec } from '@blocknote/react'
import { ArrowLeft, ArrowRight, ChevronDown, Pencil, Plus, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import { takeFresh } from './freshBlocks'
import type { pageSchema, PageEditor } from './schema'

type PageBlock = typeof pageSchema.Block

/** Asks the tabs that hold a block to show it: "go to" may point inside a hidden tab. */
const REVEAL = 'syna:reveal-block'

export function revealBlock(id: string) {
  window.dispatchEvent(new CustomEvent(REVEAL, { detail: id }))
}

interface TabInfo {
  id: string
  title: string
}

const holds = (block: PageBlock, id: string): boolean =>
  block.id === id || block.children.some((child) => holds(child, id))

const tabsOf = (editor: PageEditor, id: string): PageBlock[] =>
  ((editor.getBlock(id)?.children ?? []) as PageBlock[]).filter((child) => child.type === 'tab')

export const tabBlockSpec = createReactBlockSpec(
  { type: 'tab', propSchema: { title: { default: '' } }, content: 'none' },
  {
    // Hidden inside its tabs, whose strip shows the title; seen only when dragged out of them.
    render: ({ block }) => <p className="font-semibold">{block.props.title}</p>,
    toExternalHTML: ({ block }) => (
      <p>
        <strong>{block.props.title}</strong>
      </p>
    ),
  },
)

export const tabsBlockSpec = createReactBlockSpec(
  { type: 'tabs', propSchema: {}, content: 'none' },
  {
    render: ({ block, editor }) => (
      <TabStrip blockId={block.id} editor={editor as unknown as PageEditor} />
    ),
    toExternalHTML: () => <p />,
  },
)

function TabStrip({ blockId, editor }: { blockId: string; editor: PageEditor }) {
  const { t } = useTranslation('pages')
  const [tabs, setTabs] = useState<TabInfo[]>([])
  const [chosen, setChosen] = useState<string | null>(null)
  const [renaming, setRenaming] = useState<string | null>(null)
  const editable = editor.isEditable

  useEffect(() => {
    // The tabs are blocks beside this one: it is not drawn again when they change.
    const read = () => {
      const next = tabsOf(editor, blockId).map((tab) => ({
        id: tab.id,
        title: (tab.props as { title?: string }).title ?? '',
      }))
      setTabs((now) => (JSON.stringify(now) === JSON.stringify(next) ? now : next))
    }
    read()
    return editor.onChange(read)
  }, [editor, blockId])

  useEffect(() => {
    const reveal = (event: Event) => {
      const id = (event as CustomEvent<string>).detail
      const tab = tabsOf(editor, blockId).find((candidate) => holds(candidate, id))
      if (tab) setChosen(tab.id)
    }
    window.addEventListener(REVEAL, reveal)
    return () => window.removeEventListener(REVEAL, reveal)
  }, [editor, blockId])

  useEffect(() => {
    const timer = setTimeout(() => {
      if (!takeFresh(blockId)) return
      const first = tabsOf(editor, blockId)[0]?.children[0]
      if (first) editor.setTextCursorPosition(first.id)
      editor.focus()
    }, 0)
    return () => clearTimeout(timer)
  }, [editor, blockId])

  const active = tabs.find((tab) => tab.id === chosen)?.id ?? tabs[0]?.id
  const outer = `.bn-block-outer[data-id="${CSS.escape(blockId)}"]`

  function add() {
    const last = tabs.at(-1)
    if (!last) return
    const [made] = editor.insertBlocks(
      [{ type: 'tab', props: { title: '' }, children: [{ type: 'paragraph' }] }],
      last.id,
      'after',
    )
    if (!made) return
    setChosen(made.id)
    setRenaming(made.id)
  }

  function rename(id: string, title: string) {
    setRenaming(null)
    if (editor.getBlock(id)) editor.updateBlock(id, { type: 'tab', props: { title: title.trim() } })
  }

  function move(id: string, by: 1 | -1) {
    const index = tabs.findIndex((tab) => tab.id === id)
    const block = editor.getBlock(id)
    const beside = tabs[index + by]
    if (!block || !beside) return
    editor.transact(() => {
      editor.removeBlocks([id])
      editor.insertBlocks([block], beside.id, by === 1 ? 'after' : 'before')
    })
    setChosen(id)
  }

  return (
    <div contentEditable={false} className="w-full">
      {active ? (
        <style>{`@media not print { ${outer} > .bn-block > .bn-block-group > .bn-block-outer:has(> .bn-block > .node-tab):not([data-id="${CSS.escape(active)}"]) { display: none } }`}</style>
      ) : null}
      <div
        role="tablist"
        aria-label={t('tabs.title')}
        className="flex items-end gap-1 overflow-x-auto border-b border-border print:hidden"
      >
        {tabs.map((tab, index) => {
          const on = tab.id === active
          const title = tab.title || t('tabs.untitled')
          if (renaming === tab.id)
            return (
              <RenameTab
                key={tab.id}
                title={tab.title}
                onDone={(next) => rename(tab.id, next ?? tab.title)}
              />
            )
          return (
            <span
              key={tab.id}
              className={cn(
                '-mb-px flex shrink-0 items-center border-b-2',
                on ? 'border-secondary text-fg' : 'border-transparent text-fg-muted hover:text-fg',
              )}
            >
              <button
                type="button"
                role="tab"
                aria-selected={on}
                onClick={() => setChosen(tab.id)}
                onDoubleClick={() => (editable ? setRenaming(tab.id) : undefined)}
                className="max-w-60 cursor-pointer truncate px-2 py-1.5 text-sm font-medium"
              >
                {title}
              </button>
              {on && editable ? (
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <button
                      type="button"
                      aria-label={t('tabs.options', { title })}
                      className="-ml-1 flex size-6 cursor-pointer items-center justify-center rounded-xs text-fg-subtle hover:bg-subtle hover:text-fg"
                    >
                      <ChevronDown aria-hidden className="size-3.5" />
                    </button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="start" onCloseAutoFocus={(e) => e.preventDefault()}>
                    <DropdownMenuItem onSelect={() => setTimeout(() => setRenaming(tab.id), 0)}>
                      <Pencil aria-hidden />
                      {t('tabs.rename')}
                    </DropdownMenuItem>
                    <DropdownMenuItem disabled={index === 0} onSelect={() => move(tab.id, -1)}>
                      <ArrowLeft aria-hidden />
                      {t('tabs.left')}
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      disabled={index === tabs.length - 1}
                      onSelect={() => move(tab.id, 1)}
                    >
                      <ArrowRight aria-hidden />
                      {t('tabs.right')}
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      disabled={tabs.length === 1}
                      onSelect={() => editor.removeBlocks([tab.id])}
                    >
                      <Trash2 aria-hidden />
                      {t('tabs.delete')}
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
              ) : null}
            </span>
          )
        })}
        {editable ? (
          <button
            type="button"
            aria-label={t('tabs.add')}
            title={t('tabs.add')}
            onClick={add}
            className="mb-1 flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-sm text-fg-subtle hover:bg-subtle hover:text-fg"
          >
            <Plus aria-hidden className={iconSm} />
          </button>
        ) : null}
      </div>
    </div>
  )
}

function RenameTab({
  title,
  onDone,
}: {
  title: string
  /** With null, the title stays as it was. */
  onDone: (title: string | null) => void
}) {
  const { t } = useTranslation('pages')
  const [value, setValue] = useState(title)
  const input = useRef<HTMLInputElement>(null)
  const done = useRef(false)
  useEffect(() => input.current?.select(), [])
  const finish = (next: string | null) => {
    if (done.current) return
    done.current = true
    onDone(next)
  }
  return (
    <input
      ref={input}
      autoFocus
      value={value}
      maxLength={200}
      aria-label={t('tabs.name')}
      placeholder={t('tabs.untitled')}
      onChange={(event) => setValue(event.target.value)}
      onBlur={() => finish(value)}
      onKeyDown={(event) => {
        event.stopPropagation()
        if (event.key === 'Enter') finish(value)
        if (event.key === 'Escape') finish(null)
      }}
      className="mb-1 h-7 w-36 rounded-sm border border-border-control bg-surface px-2 text-sm font-medium text-fg outline-none focus:border-focus"
    />
  )
}

/** Where the caret is when its block sits directly in a tab. */
function inTab(editor: PageEditor) {
  const { selection } = editor.prosemirrorState
  const { $from, empty } = selection
  const at = $from.depth
  if (!empty || at < 4 || $from.node(at - 1).type.name !== 'blockContainer') return null
  if ($from.node(at - 3).firstChild?.type.name !== 'tab') return null
  return {
    id: $from.node(at - 1).attrs.id as string,
    index: $from.index(at - 2),
    kind: $from.parent.type.name,
    start: $from.parentOffset === 0,
    empty: $from.parent.content.size === 0,
  }
}

/**
 * A nested block leaves what holds it with Enter on an empty line, Backspace at its start and
 * Shift+Tab. The blocks of a tab stay in it, as the ones of a column do.
 */
export const tabKeys = createExtension({
  key: 'tabKeys',
  keyboardShortcuts: {
    Enter: ({ editor }) => {
      const page = editor as unknown as PageEditor
      const place = inTab(page)
      if (!place?.empty || place.kind !== 'paragraph') return false
      const [made] = page.insertBlocks([{ type: 'paragraph' }], place.id, 'after')
      if (made) page.setTextCursorPosition(made.id)
      return true
    },
    Backspace: ({ editor }) => {
      const page = editor as unknown as PageEditor
      const place = inTab(page)
      if (!place?.start || place.kind !== 'paragraph') return false
      if (place.index === 0) return true
      const block = page.getBlock(place.id)
      const before = page.getPrevBlock(place.id)
      if (!block || !before || block.children.length) return true
      if (!Array.isArray(before.content) || before.children.length) {
        if (place.empty) page.removeBlocks([block])
        return true
      }
      page.setTextCursorPosition(before.id, 'end')
      const joint = page.prosemirrorState.selection.from
      page.transact(() => {
        page.updateBlock(before, {
          content: [...(before.content as []), ...((block.content as []) ?? [])],
        } as never)
        page.removeBlocks([block])
      })
      page._tiptapEditor.commands.setTextSelection(joint)
      return true
    },
    'Shift-Tab': ({ editor }) => inTab(editor as unknown as PageEditor) !== null,
  },
})
