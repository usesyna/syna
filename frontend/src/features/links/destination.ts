import { pagePaths } from '@/features/pages/paths'
import { paths } from '@/lib/paths'

/** The full address of a page, from the workspace and project it lives in. */
export function pageDestination(
  workspaceSlug: string,
  projectSlug: string,
  pageId: string,
  search = '',
): string {
  return pagePaths.page(workspaceSlug, projectSlug, pageId) + search
}

/** The full address of a memory item: memories belong to a workspace, not to a project path. */
export function memoryDestination(workspaceSlug: string, itemId: string): string {
  return paths.memory(workspaceSlug, itemId)
}
