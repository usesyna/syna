import { Network } from 'lucide-react'
import { useTranslation } from 'react-i18next'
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
