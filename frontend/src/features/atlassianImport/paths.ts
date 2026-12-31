import { useSearchParams } from 'react-router'

/** The project the person was in when they went to import, so the way back leads there. */
const from = (project?: string | null) => (project ? `?project=${encodeURIComponent(project)}` : '')

/** URL builders of the import of a Confluence or Jira backup. */
export const atlassianPaths = {
  start: (workspace: string, project?: string | null) =>
    `/w/${workspace}/atlassian-import${from(project)}`,
  run: (workspace: string, importId: string, project?: string | null) =>
    `/w/${workspace}/atlassian-import/${importId}${from(project)}`,
}

export const useCameFrom = () => useSearchParams()[0].get('project')
