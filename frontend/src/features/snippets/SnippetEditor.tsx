import { BlockNoteEditor } from '@blocknote/core'
import { en, it } from '@blocknote/core/locales'
import { BlockNoteView } from '@blocknote/mantine'
import '@blocknote/mantine/style.css'
import { useCreateBlockNote } from '@blocknote/react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useFieldControl } from '@/components/ui/FormField'
import { inputClasses } from '@/components/ui/Input'
import { FormatBar } from '@/features/conversations/composer/FormatBar'
import type { MessageEditor } from '@/features/conversations/composer/schema'
import '@/features/pages/editor/editor.css'
import { EditorColorScheme } from '@/features/pages/editor/EditorColorScheme'
import { editorTheme } from '@/features/pages/editor/theme'
import { cn } from '@/lib/cn'
import { snippetSchema } from './schema'
import { type SnippetBlock, snippetMarkdown } from './text'

/** The editor of a text to insert again, kept as Markdown. */
export default function SnippetEditor({
  body,
  onChange,
}: {
  /** The text the editor opens with. */
  body: string
  onChange: (body: string) => void
}) {
  const { t, i18n } = useTranslation('snippets')
  const field = useFieldControl()
  const [attributes] = useState(() => ({
    id: field?.id ?? '',
    role: 'textbox',
    'aria-label': t('text'),
    'aria-multiline': 'true',
  }))
  const [initialContent] = useState(() => {
    const blocks = BlockNoteEditor.create({ schema: snippetSchema }).tryParseMarkdownToBlocks(body)
    return blocks.length ? blocks : undefined
  })
  const editor = useCreateBlockNote({
    initialContent,
    schema: snippetSchema,
    dictionary: {
      ...(i18n.language.startsWith('it') ? it : en),
      placeholders: { default: undefined, emptyDocument: t('textPlaceholder') },
    },
    trailingBlock: false,
    animations: false,
    domAttributes: { editor: attributes },
  })
  return (
    <div
      aria-invalid={field?.['aria-invalid']}
      aria-describedby={field?.['aria-describedby']}
      className={cn(
        inputClasses,
        'overflow-hidden focus-within:border-focus focus-within:shadow-[inset_0_0_0_0.5px_var(--color-focus),0_0_0_3px_var(--color-focus-soft)]',
      )}
    >
      <FormatBar editor={editor as unknown as MessageEditor} disabled={false} more />
      <div
        className="max-h-[40dvh] min-h-44 cursor-text overflow-y-auto px-3 py-2"
        onClick={(event) => {
          if (event.target === event.currentTarget) editor.focus()
        }}
      >
        <EditorColorScheme>
          <BlockNoteView
            editor={editor}
            theme={editorTheme}
            className="syna-editor syna-composer-editor"
            slashMenu={false}
            sideMenu={false}
            formattingToolbar={false}
            filePanel={false}
            tableHandles={false}
            emojiPicker={false}
            onChange={() =>
              onChange(
                snippetMarkdown(editor.document as unknown as SnippetBlock[], (blocks) =>
                  editor.blocksToMarkdownLossy(blocks as never),
                ),
              )
            }
          />
        </EditorColorScheme>
      </div>
    </div>
  )
}
