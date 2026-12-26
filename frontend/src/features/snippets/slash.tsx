import type { DefaultReactSuggestionItem } from '@blocknote/react'
import { TextQuote } from 'lucide-react'
import i18n from '@/i18n'
import type { PageEditor } from '@/features/pages/editor/schema'
import type { Snippet } from './api'
import { insertSnippet, snippetPreview } from './insert'

/** The "/" entries of the page editor for the texts kept to insert again. */
export function snippetSlashItems(
  editor: PageEditor,
  snippets: Snippet[],
): DefaultReactSuggestionItem[] {
  const group = i18n.getFixedT(null, 'snippets')('title')
  return snippets.map((snippet) => ({
    title: snippet.name,
    subtext: snippetPreview(snippet.body),
    aliases: ['snippet', 'testo pronto'],
    group,
    icon: <TextQuote size={18} aria-hidden />,
    onItemClick: () => insertSnippet(editor, editor.tryParseMarkdownToBlocks(snippet.body)),
  }))
}
