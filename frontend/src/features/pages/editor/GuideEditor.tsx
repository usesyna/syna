import { BlockNoteEditor, filterSuggestionItems } from '@blocknote/core'
import { _prosemirrorJSONToBlocks } from '@blocknote/core/yjs'
import { BlockNoteView } from '@blocknote/mantine'
import '@blocknote/mantine/style.css'
import { SuggestionMenuController, useCreateBlockNote } from '@blocknote/react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import './editor.css'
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
  /** ProseMirror JSON of the text as the server returns it; read once, when the editor opens. */
  content: Json | null
  editable: boolean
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
export default function GuideEditor({ content, editable, onChange, labelledBy }: GuideEditorProps) {
  const { t, i18n } = useTranslation('pages')
  const language = (i18n.resolvedLanguage ?? i18n.language)?.split('-')[0] === 'it' ? 'it' : 'en'
  // The text the editor opened with; later answers of the server do not replace what is typed.
  const [initial] = useState(() => blocksOf(content))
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
    if (!onChange) return
    return editor.onChange(() => onChange(editor.prosemirrorState.doc.toJSON() as Json))
  }, [editor, onChange])

  useEffect(() => {
    const element = editor.domElement
    if (!element || !labelledBy) return
    element.setAttribute('aria-labelledby', labelledBy)
  }, [editor, labelledBy])

  return (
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
  )
}
