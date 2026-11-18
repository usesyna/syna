import type { Project } from '@/api/hooks'
import { pagePaths } from '@/features/pages/paths'
import { sourcePaths } from '@/features/sources/paths'
import { whiteboardPaths } from '@/features/whiteboards/paths'
import { paths } from '@/lib/paths'
import type { GraphNode } from './model'

/**
 * Where a node opens in the app: its page, whiteboard, memory item or connection. A person, or
 * something whose project the reader has no way to name, has no page of its own.
 */
export function targetOf(workspace: string, node: GraphNode, projects: Project[]): string | null {
  const slug = projects.find((project) => project.id === node.project_id)?.slug
  switch (node.type) {
    case 'page':
      return slug ? pagePaths.page(workspace, slug, node.ref_id) : null
    case 'whiteboard':
      return slug ? whiteboardPaths.board(workspace, slug, node.ref_id) : null
    case 'item':
      return paths.memory(workspace, node.ref_id)
    case 'connection':
      return sourcePaths.connection(workspace, node.ref_id, slug)
    case 'project':
      return slug ? paths.project(workspace, slug) : null
    case 'person':
      return null
  }
}
