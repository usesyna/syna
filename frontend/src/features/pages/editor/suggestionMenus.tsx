import { insertOrUpdateBlockForSlashMenu } from '@blocknote/core'
import { getDefaultReactSlashMenuItems } from '@blocknote/react'
import type { DefaultReactSuggestionItem } from '@blocknote/react'
import type { TFunction } from 'i18next'
import { FilePlus, Files, FileSymlink, Flag, ListTree, Quote } from 'lucide-react'
import { livingBlockSlashItem } from '@/features/automations/living/slash'
import { embedSlashItems } from '@/features/embeds/slash'
import { withColumnItems } from './columns'
import { openReferencePicker } from './ReferenceMenu'
import type { PageEditor } from './schema'

export interface SuggestionMenu {
  /** The character that opens the menu, such as "@". */
  triggerCharacter: string
  /** Items for what was typed after the character. */
  getItems: (editor: PageEditor, query: string) => Promise<DefaultReactSuggestionItem[]>
}

/**
 * Menus opened by typing a character, besides the "/" menu of blocks. The "@"
 * menu of citations and page links is ReferenceMenu: it needs the page around it.
 */
export const suggestionMenus: SuggestionMenu[] = []

/** Where the callout goes in the "/" menu: after the quote. */
function quoteIndex(editor: PageEditor, items: DefaultReactSuggestionItem[]): number {
  const quoteTitle = editor.dictionary.slash_menu.quote.title
  return items.findIndex((item) => item.title === quoteTitle)
}

function calloutItem(
  editor: PageEditor,
  t: TFunction<'pages'>,
  group: string | undefined,
): DefaultReactSuggestionItem {
  return {
    title: t('editor.callout'),
    subtext: t('editor.calloutHelp'),
    aliases: ['callout', 'note', 'decision', 'warning', 'nota', 'decisione', 'avviso'],
    group,
    icon: <Flag size={18} aria-hidden />,
    onItemClick: () => {
      insertOrUpdateBlockForSlashMenu(editor, { type: 'callout' })
    },
  }
}

// Default items that hold a file: a text kept outside the pages has nowhere to keep one.
const FILE_ITEMS = new Set(['image', 'video', 'audio', 'file'])

/**
 * The "/" menu of a text kept outside the pages, such as an agent guide: the text blocks,
 * the callout after the quote and columns, without files, sub-pages, references or embeds.
 */
export function textSlashMenuItems(
  editor: PageEditor,
  t: TFunction<'pages'>,
): DefaultReactSuggestionItem[] {
  const items = withColumnItems(getDefaultReactSlashMenuItems(editor), editor).filter(
    (item) => !FILE_ITEMS.has((item as { key?: string }).key ?? ''),
  )
  const quote = quoteIndex(editor, items)
  items.splice(
    quote === -1 ? items.length : quote + 1,
    0,
    calloutItem(editor, t, items[quote]?.group),
  )
  return items
}

/** The "/" menu: the default blocks of the schema, the callout after the quote, then columns. */
export function slashMenuItems(
  editor: PageEditor,
  t: TFunction<'pages'>,
  /** The page the editor shows, to make whiteboards and databases under it. */
  pageId: string,
  /** Makes a sub-page and mentions it where the menu was opened. */
  createSubPage: () => void,
  openTemplates?: () => void,
): DefaultReactSuggestionItem[] {
  const items = withColumnItems(getDefaultReactSlashMenuItems(editor), editor)
  const quote = quoteIndex(editor, items)
  const callout = calloutItem(editor, t, items[quote]?.group)
  const childPages: DefaultReactSuggestionItem = {
    title: t('editor.childPages'),
    subtext: t('editor.childPagesHelp'),
    aliases: ['child pages', 'subpages', 'sub-pages', 'children', 'pagine figlie', 'sottopagine'],
    group: items[quote]?.group,
    icon: <ListTree size={18} aria-hidden />,
    onItemClick: () => {
      insertOrUpdateBlockForSlashMenu(editor, { type: 'childPages' })
    },
  }
  items.splice(quote === -1 ? items.length : quote + 1, 0, callout, childPages)
  const references: DefaultReactSuggestionItem[] = [
    {
      title: t('editor.subPage'),
      subtext: t('editor.subPageHelp'),
      aliases: ['sub-page', 'subpage', 'new page', 'page', 'sottopagina', 'nuova pagina'],
      group: t('references.group'),
      icon: <FilePlus size={18} aria-hidden />,
      onItemClick: createSubPage,
    },
    {
      title: t('references.cite'),
      subtext: t('references.citeHelp'),
      aliases: ['cite', 'citation', 'memory', 'source', 'cita', 'citazione', 'memoria', 'fonte'],
      group: t('references.group'),
      icon: <Quote size={18} aria-hidden />,
      onItemClick: () => openReferencePicker(editor, 'memory'),
    },
    {
      title: t('references.link'),
      subtext: t('references.linkHelp'),
      aliases: ['link', 'page', 'mention', 'collega', 'pagina', 'menziona'],
      group: t('references.group'),
      icon: <FileSymlink size={18} aria-hidden />,
      onItemClick: () => openReferencePicker(editor, 'page'),
    },
  ]
  if (openTemplates) {
    references.splice(1, 0, {
      title: t('templates.newPage'),
      aliases: ['template', 'modello'],
      group: t('references.group'),
      icon: <Files size={18} aria-hidden />,
      onItemClick: openTemplates,
    })
  }
  return [...items, ...references, livingBlockSlashItem(editor), ...embedSlashItems(editor, pageId)]
}
