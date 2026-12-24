import { useQueries } from '@tanstack/react-query'
import { useProjects } from '@/api/hooks'
import { fetchChildren, pageKeys } from './api'

/**
 * Whether the workspace has at least one page this person can open, and which page requests
 * failed. With `maxRank`, only pages up to that confidentiality level count (null: any level).
 */
export function usePagesProbe(workspaceId: string, maxRank: number | null = null) {
  const projects = useProjects(workspaceId)
  const roots = useQueries({
    queries: (projects.data ?? []).map((project) => ({
      queryKey: pageKeys.children(project.id, null),
      queryFn: () => fetchChildren(project.id, null),
      staleTime: 30_000,
    })),
  })
  const within = (node: { level_rank: number }) => maxRank === null || node.level_rank <= maxRank
  return {
    found: roots.some((query) => query.data?.some(within)),
    pending: !projects.data || roots.some((query) => query.isPending),
    failed: roots.filter((query) => query.isError),
  }
}

/**
 * Whether the workspace has at least one page this person can open; undefined while unknown.
 * With `maxRank`, only pages up to that confidentiality level count (null: any level).
 */
export function useHasPages(
  workspaceId: string,
  maxRank: number | null = null,
): boolean | undefined {
  const { found, pending } = usePagesProbe(workspaceId, maxRank)
  if (found) return true
  return pending ? undefined : false
}
