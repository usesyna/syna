import { paths } from '@/lib/paths'

/*
 * Where the rows of the Projects section lead, and when each is the current one.
 * The addresses are the agreed ones: "All projects" is `projects` and shares its
 * tabs with the workspace-wide tools; a project's tabs live under `p/:project`.
 */

/** The workspace-wide pages that are tabs of "All projects". */
const ALL_PROJECTS_TABS = [
  'projects',
  'review',
  'memories',
  'automations',
  'sources',
  'health',
  'graph',
]

/** The tabs of a project page, after its overview. */
const PROJECT_TABS = ['review', 'memories', 'automations', 'sources', 'health', 'graph', 'settings']

export const placePaths = {
  allProjects: paths.projects,
}

function under(pathname: string, base: string): boolean {
  return pathname === base || pathname.startsWith(`${base}/`)
}

/**
 * "All projects" is current on its own page and on every one of its tabs, but not in the rule
 * editor: a page of its own, which may be about one project or none.
 */
export function isAllProjectsCurrent(pathname: string, workspace: string): boolean {
  const automations = `/w/${workspace}/automations`
  if (pathname === `${automations}/new` || /\/automations\/[^/]+\/edit$/.test(pathname)) {
    return false
  }
  return ALL_PROJECTS_TABS.some((tab) => under(pathname, `/w/${workspace}/${tab}`))
}

/**
 * A project's name is current on the project page and on every tab of it, but not
 * on its pages, whiteboards or trash: those are rows of their own in the tree.
 */
export function isProjectCurrent(pathname: string, projectHref: string): boolean {
  return (
    pathname === projectHref || PROJECT_TABS.some((tab) => under(pathname, `${projectHref}/${tab}`))
  )
}
