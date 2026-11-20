import { useTranslation } from 'react-i18next'
import type { Workspace } from '@/api/hooks'
import { useWorkspaces } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Tooltip } from '@/components/ui/Tooltip'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'

/*
 * Conversations of other workspaces: direct and group conversations, and the channels
 * shown in all workspaces, are listed in every workspace their people open. Each still
 * belongs to its own workspace, where it opens: its people, levels and emoji are there.
 */

interface Placed {
  id: string
  workspace_id: string
}

/** The workspace a conversation belongs to, when it is not the one being browsed. */
export function homeWorkspaceOf(
  conversation: { workspace_id: string },
  workspaces: Workspace[],
  currentId: string,
): Workspace | undefined {
  if (conversation.workspace_id === currentId) return undefined
  return workspaces.find((workspace) => workspace.id === conversation.workspace_id)
}

/** {@link homeWorkspaceOf} for the workspace being browsed. */
export function useHomeWorkspaces() {
  const current = useCurrentWorkspace()
  const workspaces = useWorkspaces()
  return (conversation: { workspace_id: string }) =>
    homeWorkspaceOf(conversation, workspaces, current.id)
}

/** Where conversations open: in their own workspace. */
export function useConversationHref() {
  const current = useCurrentWorkspace()
  const workspaces = useWorkspaces()
  return (conversation: Placed, messageId?: string) => {
    const home = workspaces.find((workspace) => workspace.id === conversation.workspace_id)
    return paths.conversation(home?.slug ?? current.slug, conversation.id, messageId)
  }
}

/** The size of the mark of a workspace next to a conversation's name. */
export const workspaceMark = '[--avatar-size:calc(var(--spacing)*3.5)]'

/** A quiet mark of the workspace a conversation belongs to, named in its tooltip. */
export function HomeWorkspaceTag({
  workspace,
  className,
}: {
  workspace: Workspace
  className?: string
}) {
  const { t } = useTranslation('conversations')
  const label = t('elsewhere.in', { name: workspace.name })
  return (
    <Tooltip content={label}>
      <span className={cn('inline-grid shrink-0 place-items-center opacity-80', className)}>
        <Avatar
          name={workspace.name}
          icon={workspace.icon}
          size="xs"
          shape="square"
          decorative
          className={workspaceMark}
        />
        <span className="sr-only">{label}</span>
      </span>
    </Tooltip>
  )
}
