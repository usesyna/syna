import type { DefaultReactSuggestionItem } from '@blocknote/react'
import { CopyPlus, RefreshCw } from 'lucide-react'
import i18n from '@/i18n'
import type { PageEditor } from '@/features/pages/editor/schema'
import { requestSynced } from './state'

/** The "/" entries of synced blocks: show one from another page, or make the original here. */
export function syncedBlockSlashItems(
  editor: PageEditor,
  hostId: string,
): DefaultReactSuggestionItem[] {
  const t = i18n.getFixedT(null, 'syncedBlocks')
  const group = t('slash.group')
  const ask = (kind: 'pick' | 'create') => () =>
    requestSynced({ kind, hostId, anchorId: editor.getTextCursorPosition().block.id })
  return [
    {
      title: t('slash.insert'),
      subtext: t('slash.insertHelp'),
      aliases: ['synced', 'sync', 'shared', 'sincronizzato', 'condiviso'],
      group,
      icon: <RefreshCw size={18} aria-hidden />,
      onItemClick: ask('pick'),
    },
    {
      title: t('slash.create'),
      subtext: t('slash.createHelp'),
      aliases: ['synced', 'sync', 'new synced block', 'sincronizzato', 'nuovo'],
      group,
      icon: <CopyPlus size={18} aria-hidden />,
      onItemClick: ask('create'),
    },
  ]
}
