import { insertOrUpdateBlockForSlashMenu } from '@blocknote/core'
import { getDefaultReactSlashMenuItems } from '@blocknote/react'
import type { DefaultReactSuggestionItem } from '@blocknote/react'
import type { TFunction } from 'i18next'
import { Flag } from 'lucide-react'
import type { PageEditor } from './schema'

export interface SuggestionMenu {
  /** The character that opens the menu, such as "@". */
  triggerCharacter: string
  /** Items for what was typed after the character. */
  getItems: (editor: PageEditor, query: string) => Promise<DefaultReactSuggestionItem[]>
}

/**
 * Menus opened by typing a character, besides the "/" menu of blocks.
 *
 * Inline memory citations register their "@" menu here: items that search the
 * memory and insert the citation inline content declared in `schema.ts`.
 */
export const suggestionMenus: SuggestionMenu[] = []

/** The "/" menu: the default blocks of the schema, plus the callout after the quote. */
export function slashMenuItems(
  editor: PageEditor,
  t: TFunction<'pages'>,
): DefaultReactSuggestionItem[] {
  const items = getDefaultReactSlashMenuItems(editor)
  const quoteTitle = editor.dictionary.slash_menu.quote.title
  const quote = items.findIndex((item) => item.title === quoteTitle)
  const callout: DefaultReactSuggestionItem = {
    title: t('editor.callout'),
    subtext: t('editor.calloutHelp'),
    aliases: ['callout', 'note', 'decision', 'warning', 'nota', 'decisione', 'avviso'],
    group: items[quote]?.group,
    icon: <Flag size={18} aria-hidden />,
    onItemClick: () => {
      insertOrUpdateBlockForSlashMenu(editor, { type: 'callout' })
    },
  }
  items.splice(quote === -1 ? items.length : quote + 1, 0, callout)
  return items
}
