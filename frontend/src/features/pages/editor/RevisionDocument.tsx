import { BlockNoteEditor } from '@blocknote/core'
import { en, it } from '@blocknote/core/locales'
import { _prosemirrorJSONToBlocks } from '@blocknote/core/yjs'
import { BlockNoteView } from '@blocknote/mantine'
import '@blocknote/mantine/style.css'
import { useEffect, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import './editor.css'
import { EditorColorScheme } from './EditorColorScheme'
import { withPlainAnchors } from '@/features/comments/anchor'
import { SyncedBlockPreview } from '@/features/syncedBlocks/preview'
import { hasPageContent } from './blocks'
import { pageExtensions, pageSchema } from './schema'
import type { PageBlock } from './schema'
import { editorTheme } from './theme'

interface RevisionDocumentProps {
  /** ProseMirror JSON of the page, as the server keeps it. */
  content: Record<string, unknown> | null
  /** The plain text of the same version, shown when the content cannot be laid out. */
  text: string
  onContentChange?: (hasContent: boolean) => void
}

/** A past version of a page, laid out like the page itself and read-only. */
export default function RevisionDocument({
  content,
  text,
  onContentChange,
}: RevisionDocumentProps) {
  const { i18n } = useTranslation()
  const language = i18n.resolvedLanguage === 'it' ? 'it' : 'en'
  const editor = useMemo(() => {
    let blocks: PageBlock[] = []
    if (content) {
      try {
        blocks = _prosemirrorJSONToBlocks(
          BlockNoteEditor.create({ schema: pageSchema, extensions: pageExtensions }),
          withPlainAnchors(content),
        )
      } catch {
        // A block this version of the editor does not know: fall back to the text.
        blocks = []
      }
    }
    if (blocks.length === 0 && text.trim()) {
      blocks = text.split('\n').map((line) => ({ type: 'paragraph', content: line }))
    }
    return BlockNoteEditor.create({
      schema: pageSchema,
      extensions: pageExtensions,
      dictionary: language === 'it' ? it : en,
      initialContent: blocks.length ? blocks : undefined,
    })
  }, [content, text, language])

  useEffect(() => {
    onContentChange?.(hasPageContent(editor.document))
  }, [editor, onContentChange])

  return (
    <SyncedBlockPreview.Provider value>
      <EditorColorScheme>
        <BlockNoteView
          editor={editor}
          editable={false}
          theme={editorTheme}
          sideMenu={false}
          formattingToolbar={false}
          className="syna-editor"
        />
      </EditorColorScheme>
    </SyncedBlockPreview.Provider>
  )
}
