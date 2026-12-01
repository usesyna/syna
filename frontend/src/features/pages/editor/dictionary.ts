import { en, it } from '@blocknote/core/locales'
import type { TFunction } from 'i18next'
import { columnsDictionary } from './columns'

/** "Numbered List" as the rest of the app writes it: "Numbered list", "Elenco numerato". */
function sentenceCase(text: string): string {
  return text.charAt(0) + text.slice(1).toLowerCase()
}

/** BlockNote's menu in sentence case, with one Italian name for the basic blocks. */
function slashMenuInSentenceCase(menu: typeof it.slash_menu): typeof it.slash_menu {
  return Object.fromEntries(
    Object.entries(menu).map(([key, item]) => {
      const group = sentenceCase(item.group)
      return [
        key,
        {
          ...item,
          title: sentenceCase(item.title),
          group: group === 'Blocchi base' ? 'Blocchi di base' : group,
        },
      ]
    }),
  ) as typeof it.slash_menu
}

/** The editor's strings in the language of the app, with those of columns. */
export function dictionaryFor(language: 'en' | 'it', t: TFunction<'pages'>) {
  const words = language === 'it' ? it : en
  const base = { ...words, slash_menu: slashMenuInSentenceCase(words.slash_menu) }
  return { ...base, multi_column: columnsDictionary(t, base.slash_menu.paragraph.group) }
}
