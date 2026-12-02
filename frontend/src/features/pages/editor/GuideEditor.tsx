import { BlockNoteEditor, filterSuggestionItems } from '@blocknote/core'
import { _prosemirrorJSONToBlocks } from '@blocknote/core/yjs'
import { BlockNoteView } from '@blocknote/mantine'
import '@blocknote/mantine/style.css'
import { SuggestionMenuController, useCreateBlockNote } from '@blocknote/react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import './editor.css'
import { EditorColorScheme } from './EditorColorScheme'
import { BlockSideMenu } from './BlockMenu'
import { ColumnsInEditor, pageDropCursor } from './columns'
import { dictionaryFor } from './dictionary'
import { pageExtensions, pageSchema } from './schema'
import type { PageBlock, PageEditor } from './schema'
import { SlashMenu } from './SlashMenu'
import { textSlashMenuItems } from './suggestionMenus'
import { editorTheme } from './theme'

type Json = Record<string, unknown>

export interface GuideEditorProps {
  /**
   * ProseMirror JSON of the text as the server returns it. A newer one replaces what the editor
   * shows while it holds no draft.
   */
  content: Json | null
  editable: boolean
  /** Whether the editor holds changes not saved yet: a newer text does not replace them. */
  dirty?: boolean
  /** The text as ProseMirror JSON after each change. */
  onChange?: (content: Json) => void
  /** The id of the element that names the text, for assistive technology. */
  labelledBy?: string
}

function blocksOf(content: Json | null): PageBlock[] | undefined {
  if (!content) return undefined
  try {
    const blocks = _prosemirrorJSONToBlocks(
      BlockNoteEditor.create({ schema: pageSchema, extensions: pageExtensions }),
      content,
    ) as PageBlock[]
    return blocks.length ? blocks : undefined
  } catch {
    return undefined
  }
}

/**
 * The page editor for a text kept outside the pages, such as an agent guide: the same blocks,
 * menus and look, with no shared document, no references, no embeds and no files.
 */
export default function GuideEditor({
  content,
  editable,
  dirty = false,
  onChange,
  labelledBy,
}: GuideEditorProps) {
  const { t, i18n } = useTranslation('pages')
  const language = (i18n.resolvedLanguage ?? i18n.language)?.split('-')[0] === 'it' ? 'it' : 'en'
  // The text the first editor opened with. Another one (a change of language) opens with it
  // too, and then gets what the one before it showed.
  const [initial] = useState(() => blocksOf(content))
  // The editor that got the latest text of the server, and that text.
  const shown = useRef<{ editor: unknown; content: Json | null }>({ editor: null, content })
  // What the editor shows now: the text of the server, or the person's draft.
  const latest = useRef(content)
  // Set while a newer text replaces the blocks: that is no change of the person's.
  const replacing = useRef(false)
  const editor = useCreateBlockNote(
    {
      schema: pageSchema,
      extensions: pageExtensions,
      dictionary: dictionaryFor(language, i18n.getFixedT(language, 'pages')),
      dropCursor: pageDropCursor,
      initialContent: initial,
    },
    [language],
  )

  useEffect(() => {
    return editor.onChange(() => {
      if (replacing.current) return
      const shownNow = editor.prosemirrorState.doc.toJSON() as Json
      latest.current = shownNow
      onChange?.(shownNow)
    })
  }, [editor, onChange])

  // A newer text of the server (a refetch after a cached one, a save) replaces what is shown,
  // unless the person is changing it. A new editor gets what the one before it showed.
  useEffect(() => {
    const replacement = shown.current.editor !== null && shown.current.editor !== editor
    const newer = content !== shown.current.content && !dirty
    if (shown.current.editor === null) shown.current.editor = editor
    if (!replacement && !newer) return
    if (newer) latest.current = content
    shown.current = { editor, content: newer ? content : shown.current.content }
    const blocks = blocksOf(latest.current) ?? [{ type: 'paragraph' as const }]
    replacing.current = true
    try {
      editor.replaceBlocks(editor.document, blocks)
    } finally {
      replacing.current = false
    }
  }, [editor, content, dirty])

  useEffect(() => {
    const element = editor.domElement
    if (!element || !labelledBy) return
    element.setAttribute('aria-labelledby', labelledBy)
  }, [editor, labelledBy])

  return (
    <EditorColorScheme>
      <BlockNoteView
        editor={editor}
        editable={editable}
        theme={editorTheme}
        slashMenu={false}
        sideMenu={false}
        className="syna-editor"
      >
        {editable && <BlockSideMenu />}
        <ColumnsInEditor />
        <SuggestionMenuController
          triggerCharacter="/"
          getItems={async (query) =>
            filterSuggestionItems(textSlashMenuItems(editor as unknown as PageEditor, t), query)
          }
          suggestionMenuComponent={SlashMenu}
        />
      </BlockNoteView>
    </EditorColorScheme>
  )
}
