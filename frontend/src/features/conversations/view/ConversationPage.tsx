import { Navigate, useLocation, useMatch, useParams } from 'react-router'
import { paths } from '@/lib/paths'

/** Preserve message and reply links from workspace-scoped conversation URLs. */
export function ConversationPage() {
  const { conversationId } = useParams()
  const reply = useMatch('/w/:workspace/c/:conversationId/t/:messageId')?.params.messageId
  const search = new URLSearchParams(useLocation().search)
  return (
    <Navigate
      replace
      to={paths.messageThread(conversationId!, {
        reply,
        message: search.get('message') ?? undefined,
        split: search.get('list') === '1',
      })}
    />
  )
}
