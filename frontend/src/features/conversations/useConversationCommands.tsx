import {
  Bookmark,
  CalendarClock,
  Compass,
  Hash,
  Inbox,
  MessageSquarePlus,
  MessagesSquare,
  Smile,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import type { Workspace } from '@/api/hooks'
import type { PaletteCommand } from '@/features/shell/CommandPalette'
import { isGuest } from '@/features/guests/access'
import { paths } from '@/lib/paths'
import { openDialog } from './manage/dialogs'

/** The keys that open the unread conversations from anywhere in a workspace. */
export const UNREAD_SHORTCUT = '⇧⌥U'

/**
 * Conversations in the command palette: every channel and person is a result
 * of ⌘K, and the ways to start one are commands.
 */
export function useConversationCommands(workspace: Workspace | undefined): PaletteCommand[] {
  const { t } = useTranslation('conversations')
  const navigate = useNavigate()
  const company = workspace?.kind === 'company'
  if (!workspace || !company) return []
  const ws = workspace.slug
  const group = t('palette.group')
  const go = (href: string) => () => void navigate(href)

  const commands: PaletteCommand[] = [
    {
      id: 'conversations-switch',
      label: t('palette.switch'),
      group,
      icon: <MessagesSquare aria-hidden />,
      keywords: ['go', 'vai', 'channel', 'canale', 'conversation', 'conversazione'],
      onSelect: () => openDialog('switch'),
    },
    {
      id: 'conversations-new-message',
      label: t('palette.newMessage'),
      group,
      icon: <MessageSquarePlus aria-hidden />,
      keywords: ['direct', 'dm', 'messaggio', 'scrivi'],
      onSelect: () => openDialog('direct'),
    },
    {
      id: 'conversations-unread',
      label: t('palette.unread'),
      group,
      icon: <Inbox aria-hidden />,
      keywords: ['unread', 'non letti', 'novità'],
      hint: UNREAD_SHORTCUT,
      href: paths.conversations(ws, 'unread'),
      onSelect: go(paths.conversations(ws, 'unread')),
    },
    {
      id: 'conversations-threads',
      label: t('threads.title'),
      group,
      icon: <MessagesSquare aria-hidden />,
      href: paths.conversations(ws, 'threads'),
      onSelect: go(paths.conversations(ws, 'threads')),
    },
    {
      id: 'conversations-saved',
      label: t('saved.title'),
      group,
      icon: <Bookmark aria-hidden />,
      href: paths.conversations(ws, 'saved'),
      onSelect: go(paths.conversations(ws, 'saved')),
    },
    {
      id: 'conversations-scheduled',
      label: t('scheduled.title'),
      group,
      icon: <CalendarClock aria-hidden />,
      keywords: ['send later', 'schedule', 'programmati', 'invia più tardi'],
      href: paths.conversations(ws, 'scheduled'),
      onSelect: go(paths.conversations(ws, 'scheduled')),
    },
    ...(isGuest(workspace)
      ? []
      : [
          {
            id: 'conversations-browse',
            label: t('palette.browse'),
            group,
            icon: <Compass aria-hidden />,
            keywords: ['channels', 'canali', 'join', 'entra'],
            onSelect: () => openDialog('browse'),
          },
        ]),
    {
      id: 'conversations-status',
      label: t('palette.status'),
      group,
      icon: <Smile aria-hidden />,
      keywords: ['status', 'stato', 'away', 'assente'],
      onSelect: () => openDialog('status'),
    },
  ]
  if (workspace.role !== 'viewer' && !isGuest(workspace)) {
    commands.push({
      id: 'conversations-new-channel',
      label: t('palette.newChannel'),
      group,
      icon: <Hash aria-hidden />,
      keywords: ['channel', 'canale'],
      onSelect: () => openDialog('channel'),
    })
  }

  return commands
}
