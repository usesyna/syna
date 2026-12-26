import { insertOrUpdateBlockForSlashMenu } from '@blocknote/core'
import type { DefaultReactSuggestionItem } from '@blocknote/react'
import { CodeXml, Kanban, LayoutDashboard, Link2, ListFilter, Table2 } from 'lucide-react'
import i18n from '@/i18n'
import type { PageEditor } from '@/features/pages/editor/schema'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { requestEmbed } from './state'
import type { EmbedRequest } from './state'

function places(count: number) {
  return {
    type: 'columnList',
    children: Array.from({ length: count }, () => ({
      type: 'column',
      children: [{ type: 'databaseView' }],
    })),
  }
}

/** The "/" entries that put a whiteboard or a database in the page, where the menu opened. */
export function embedSlashItems(editor: PageEditor, hostId: string): DefaultReactSuggestionItem[] {
  const t = i18n.getFixedT(null, 'embeds')
  const group = t('slash.group')
  const ask = (kind: EmbedRequest['kind']) => () =>
    requestEmbed({ kind, hostId, anchorId: editor.getTextCursorPosition().block.id })
  return [
    {
      title: t('slash.newHtml'),
      subtext: t('slash.newHtmlHelp'),
      aliases: ['html', 'css', 'javascript', 'code', 'codice'],
      group,
      icon: <CodeXml size={18} aria-hidden />,
      onItemClick: ask('newHtml'),
    },
    {
      title: t('slash.existingHtml'),
      subtext: t('slash.existingHtmlHelp'),
      aliases: ['html', 'embed', 'esistente'],
      group,
      icon: <Link2 size={18} aria-hidden />,
      onItemClick: ask('pickHtml'),
    },
    {
      title: t('slash.newWhiteboard'),
      subtext: t('slash.newWhiteboardHelp'),
      aliases: ['whiteboard', 'board', 'draw', 'sketch', 'lavagna', 'disegno', 'schizzo'],
      group,
      icon: <BoardIcon className="size-4.5" />,
      onItemClick: ask('newWhiteboard'),
    },
    {
      title: t('slash.existingWhiteboard'),
      subtext: t('slash.existingWhiteboardHelp'),
      aliases: ['whiteboard', 'embed', 'lavagna', 'esistente'],
      group,
      icon: <Link2 size={18} aria-hidden />,
      onItemClick: ask('pickWhiteboard'),
    },
    {
      title: t('slash.inlineDatabase'),
      subtext: t('slash.inlineDatabaseHelp'),
      aliases: ['database', 'table', 'inline', 'tabella', 'database in linea'],
      group,
      icon: <Table2 size={18} aria-hidden />,
      onItemClick: ask('newDatabase'),
    },
    {
      title: t('slash.linkedView'),
      subtext: t('slash.linkedViewHelp'),
      aliases: ['linked', 'view', 'database', 'board', 'kanban', 'calendar', 'vista', 'collegata'],
      group,
      icon: <Kanban size={18} aria-hidden />,
      onItemClick: ask('pickDatabase'),
    },
    {
      title: t('slash.dashboard'),
      subtext: t('slash.dashboardHelp'),
      aliases: ['dashboard', 'charts', 'numbers', 'report', 'cruscotto', 'grafici', 'numeri'],
      group,
      icon: <LayoutDashboard size={18} aria-hidden />,
      onItemClick: () => {
        // Numbers above, charts below: each place asks for its view.
        const line = editor.getTextCursorPosition().block
        const added = editor.insertBlocks(
          [{ type: 'databaseFilter' }, places(3), places(2), { type: 'paragraph' }] as never,
          line,
          'after',
        )
        // The line where "/" was typed is empty now.
        editor.removeBlocks([line])
        editor.setTextCursorPosition(added.at(-1)!)
      },
    },
    {
      title: t('slash.filter'),
      subtext: t('slash.filterHelp'),
      aliases: ['filter', 'dashboard', 'dates', 'person', 'filtro', 'date', 'persona'],
      group,
      icon: <ListFilter size={18} aria-hidden />,
      onItemClick: () => insertOrUpdateBlockForSlashMenu(editor, { type: 'databaseFilter' }),
    },
  ]
}
