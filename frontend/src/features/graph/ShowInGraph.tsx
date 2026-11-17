import { Network } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Button } from '@/components/ui/Button'
import { DropdownMenuItem } from '@/components/ui/DropdownMenu'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { graphNodeId } from './model'
import type { NodeType } from './model'
import { graphPaths } from './paths'
import { useNavigate } from 'react-router'

/** "Show in graph" as an item of an actions menu: opens the graph centred on this page, memory or whiteboard. */
export function ShowInGraphItem({ type, id }: { type: Exclude<NodeType, 'project'>; id: string }) {
  const { t } = useTranslation('graph')
  const workspace = useCurrentWorkspace()
  const navigate = useNavigate()
  return (
    <DropdownMenuItem
      icon={<Network aria-hidden />}
      onSelect={() => void navigate(graphPaths.node(workspace.slug, graphNodeId(type, id)))}
    >
      {t('action.showInGraph')}
    </DropdownMenuItem>
  )
}

/** "Show in graph" as a button, for a project: its overview in the graph. */
export function ShowProjectInGraph({ projectId }: { projectId: string }) {
  const { t } = useTranslation('graph')
  const workspace = useCurrentWorkspace()
  return (
    <Button asChild>
      <Link to={graphPaths.project(workspace.slug, projectId)}>
        <Network aria-hidden />
        {t('action.showInGraph')}
      </Link>
    </Button>
  )
}
