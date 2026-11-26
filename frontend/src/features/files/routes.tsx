import type { RouteObject } from 'react-router'
import type { FeatureRoutes } from '@/app/featureRoutes'

const page = async () => ({
  Component: (await import('./library/FilesPage')).FilesPage,
})

/**
 * The files of a project are a tab of the project (not of "All projects"): the
 * projects feature mounts these routes. A file's own address opens the tab on it.
 */
export const filesTool = {
  workspace: [],
  // One route, so that opening a file keeps the tab as it was.
  project: [{ path: 'files/:fileId?', lazy: page }],
} satisfies { workspace: RouteObject[]; project: RouteObject[] }

export default {} satisfies FeatureRoutes
