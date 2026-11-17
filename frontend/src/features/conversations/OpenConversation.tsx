import { MessagesSquare } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useWorkspaces } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { paths } from '@/lib/paths'

/**
 * For a memory that mirrors messages (backend messaging/mirror.py): opens the
 * conversation at the first of those messages. Nothing for other memories.
 */
export function OpenConversationButton({
  item,
}: {
  item: { workspace_id: string; metadata?: Record<string, unknown> | null }
}) {
  const { t } = useTranslation('conversations')
  const workspace = useWorkspaces().find((entry) => entry.id === item.workspace_id)
  const conversationId = item.metadata?.conversation_id
  const messageId = item.metadata?.message_id
  if (!workspace || typeof conversationId !== 'string' || typeof messageId !== 'string') return null
  return (
    <Button asChild size="sm">
      <Link to={paths.conversation(workspace.slug, conversationId, messageId)}>
        <MessagesSquare aria-hidden />
        {t('memory.open')}
      </Link>
    </Button>
  )
}
