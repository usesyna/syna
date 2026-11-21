import type { Workspace } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'

export function WorkspaceMark({ workspace }: { workspace: Workspace }) {
  const name = useWorkspaceLabel()(workspace)
  return (
    <Avatar
      name={name}
      icon={workspace.icon}
      shape="square"
      size="xs"
      className="[--avatar-size:calc(var(--spacing)*3.5)]"
      decorative
    />
  )
}
