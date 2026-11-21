import { useEffect } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { useMe } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { paths } from '@/lib/paths'
import { useAssistantEvents } from './assistant/answering'
import { useMessagingEvents } from './events'
import { ChannelBrowser } from './manage/ChannelBrowser'
import { CreateChannelDialog } from './manage/CreateChannelDialog'
import { useConversationDialogs } from './manage/dialogs'
import { NewMessageDialog } from './manage/NewMessageDialog'
import { SwitcherDialog } from './manage/SwitcherDialog'
import { StatusDialog } from '@/features/account/status/StatusDialog'

/**
 * What conversations need wherever the person is in a workspace: caches kept
 * live from the realtime stream, the dialogs the sidebar and the palette open,
 * and the shortcut to what is unread (⇧⌥U). Mounted once by the shell.
 */
export function ConversationsRuntime({ workspace }: { workspace: Workspace }) {
  const me = useMe().data!.user.id
  const navigate = useNavigate()
  const { pathname, search } = useLocation()
  const split =
    pathname === paths.allMessages() ||
    (pathname.startsWith('/messages/') && new URLSearchParams(search).get('list') === '1')
  useMessagingEvents(workspace.id, me)
  useAssistantEvents()
  const { current, close } = useConversationDialogs()

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.shiftKey && event.altKey && event.code === 'KeyU') {
        event.preventDefault()
        void navigate(paths.conversations(workspace.slug, 'unread'))
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [navigate, workspace.slug])

  switch (current.kind) {
    case 'channel':
      return (
        <CreateChannelDialog workspace={workspace} projectId={current.projectId} onClose={close} />
      )
    case 'direct':
      return <NewMessageDialog workspace={workspace} onClose={close} split={split} />
    case 'browse':
      return <ChannelBrowser workspace={workspace} onClose={close} />
    case 'status':
      return <StatusDialog onClose={close} />
    case 'switch':
      return <SwitcherDialog workspace={workspace} onClose={close} />
    default:
      return null
  }
}
