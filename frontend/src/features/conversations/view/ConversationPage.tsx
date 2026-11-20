import { ArrowLeft, Lock } from 'lucide-react'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useMatch, useParams, useSearchParams } from 'react-router'
import { isApiError } from '@/api/client'
import { useWorkspaces } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { useConversation } from '../api'
import { rememberConversation } from '../recent'
import { ConversationView } from './ConversationView'
import { MessageListSkeleton } from './MessageList'

/** /w/:workspace/c/:conversationId(/t/:messageId)?message=<id> */
export function ConversationPage() {
  const { conversationId } = useParams()
  const messageId = useMatch('/w/:workspace/c/:conversationId/t/:messageId')?.params.messageId
  const [search] = useSearchParams()
  const workspace = useCurrentWorkspace()
  const workspaces = useWorkspaces()
  const conversation = useConversation(conversationId)

  useEffect(() => {
    // One of another workspace is remembered there, once it opens in it.
    if (conversation.data?.workspace_id === workspace.id) {
      rememberConversation(workspace.id, conversation.data.id)
    }
  }, [workspace.id, conversation.data])

  if (conversation.isPending) {
    return (
      <div className="flex h-full flex-col" aria-busy>
        <MessageListSkeleton />
      </div>
    )
  }
  if (conversation.isError) {
    if (isApiError(conversation.error, 404) || isApiError(conversation.error, 403)) {
      return <Unavailable />
    }
    return (
      <div className="grid h-full place-items-center p-6">
        <LoadError error={conversation.error} onRetry={() => void conversation.refetch()} />
      </div>
    )
  }
  if (conversation.data.workspace_id !== workspace.id) {
    // Listed in another workspace, it opens in its own, with its people and levels.
    const home = workspaces.find((item) => item.id === conversation.data.workspace_id)
    if (!home) return <Unavailable />
    const target = messageId
      ? paths.conversationThread(home.slug, conversation.data.id, messageId)
      : paths.conversation(home.slug, conversation.data.id, search.get('message') ?? undefined)
    return <Navigate to={target} replace />
  }
  return (
    <ConversationView
      key={conversation.data.id}
      conversation={conversation.data}
      threadId={messageId ?? null}
      target={search.get('message')}
    />
  )
}

/** Private, removed or never there: the same words, so nothing is revealed. */
function Unavailable() {
  const { t } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  usePageTitle(t('unavailable.title'))
  return (
    <div className="grid h-full place-items-center p-6">
      <EmptyState
        icon={Lock}
        title={t('unavailable.title')}
        description={t('unavailable.body')}
        titleAs="h2"
        actions={
          <Button asChild>
            <Link to={paths.conversations(workspace.slug)}>
              <ArrowLeft aria-hidden className="size-4" />
              {t('unavailable.back')}
            </Link>
          </Button>
        }
      />
    </div>
  )
}
