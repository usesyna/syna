import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { useProjects, useWorkspaces } from '@/api/hooks'
import { automationPaths } from '@/features/automations/paths'
import { fetchConversation } from '@/features/conversations/api'
import { pagePaths } from '@/features/pages/paths'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { fetchWhiteboard } from '@/features/whiteboards/api'
import { whiteboardPaths } from '@/features/whiteboards/paths'
import { paths } from '@/lib/paths'
import { describeAgentWrite } from './describe'
import type { AuditEvent } from './describe'

/** Resolve titles through the normal read endpoints; the audit record holds only ids. */
async function loadTarget(type: string, id: string, workspace: string) {
  switch (type) {
    case 'page':
    case 'database':
    case 'database_row':
    case 'database_view': {
      const page = await unwrap(
        api.GET('/api/v1/pages/{page_id}', { params: { path: { page_id: id } } }),
      )
      return { name: page.title, href: page.trashed_at ? null : pagePaths.page(workspace, '-', id) }
    }
    case 'whiteboard': {
      const board = await fetchWhiteboard(id)
      return {
        name: board.title,
        href: board.trashed_at ? null : whiteboardPaths.board(workspace, '-', id),
      }
    }
    case 'conversation': {
      const conversation = await fetchConversation(id)
      return {
        name: conversation.name ? `#${conversation.name}` : null,
        href: paths.conversation(workspace, id),
      }
    }
    case 'memory_item': {
      const item = await unwrap(
        api.GET('/api/v1/memory/items/{item_id}', { params: { path: { item_id: id } } }),
      )
      return { name: item.title, href: item.trashed_at ? null : paths.memory(workspace, id) }
    }
    case 'automation_rule': {
      const rule = await unwrap(
        api.GET('/api/v1/automation-rules/{rule_id}', { params: { path: { rule_id: id } } }),
      )
      return { name: rule.name, href: automationPaths.rule(workspace, id) }
    }
    default:
      return null
  }
}

export function AgentWrite({ event, personal = false }: { event: AuditEvent; personal?: boolean }) {
  const { t } = useTranslation('audit')
  const workspaces = useWorkspaces()
  const workspaceLabel = useWorkspaceLabel()
  const workspace = workspaces.find((item) => item.id === event.workspace_id)
  const type = event.target_type
  const id = type === 'database_view' ? event.metadata.database_id : event.target_id
  const projects = useProjects(type === 'project' ? workspace?.id : undefined)
  const project = projects.isSuccess ? projects.data.find((item) => item.id === id) : undefined
  const target = useQuery({
    queryKey: ['audit-target', type, id, workspace?.slug],
    queryFn: () => loadTarget(type!, id as string, workspace!.slug),
    enabled: Boolean(
      workspace && type && type !== 'workspace' && type !== 'project' && typeof id === 'string',
    ),
    retry: false,
  })
  const destination =
    workspace && type === 'workspace'
      ? { name: workspaceLabel(workspace), href: paths.workspace(workspace.slug) }
      : workspace && project
        ? { name: project.name, href: paths.project(workspace.slug, project.slug) }
        : target.isSuccess
          ? target.data
          : null

  return (
    <>
      <span>{describeAgentWrite(event, t, destination?.name, personal)}</span>
      {destination?.href ? (
        <Link
          className="font-medium text-secondary-text underline-offset-2 hover:underline"
          to={destination.href}
          aria-label={t('mcp.open', { target: destination.name || t('mcp.target') })}
        >
          {t('mcp.openLabel')}
        </Link>
      ) : null}
    </>
  )
}
