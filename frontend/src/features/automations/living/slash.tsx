import type { DefaultReactSuggestionItem } from '@blocknote/react'
import { ListChecks } from 'lucide-react'
import i18n from '@/i18n'
import type { PageEditor } from '@/features/pages/editor/schema'
import { openLivingBlockDialog } from './events'

/** The "/" menu entry: a block that keeps answering a question, placed where the menu opened. */
export function livingBlockSlashItem(editor: PageEditor): DefaultReactSuggestionItem {
  return {
    title: i18n.t('automations:living.slashTitle'),
    subtext: i18n.t('automations:living.slashHelp'),
    aliases: ['living', 'block', 'automatic', 'answer', 'blocco', 'vivo', 'automatico', 'risposta'],
    group: i18n.t('pages:references.group'),
    icon: <ListChecks size={18} aria-hidden />,
    onItemClick: () => openLivingBlockDialog({ anchorId: editor.getTextCursorPosition().block.id }),
  }
}
