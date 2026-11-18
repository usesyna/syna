import type { RouteObject } from 'react-router'
import type { FeatureRoutes } from '@/app/featureRoutes'

const sources: RouteObject = {
  path: 'sources',
  lazy: async () => ({ Component: (await import('./SourcesPage')).SourcesPage }),
}

/**
 * The list of sources is a tab of each project (its own) and of "All projects"
 * (every source the person may see): the projects feature mounts these routes.
 */
export const sourcesTool = { workspace: [sources], project: [sources] }

const catalogue = async () => ({ Component: (await import('./CatalogPage')).CatalogPage })
const setup = async () => ({ Component: (await import('./SetupPage')).SetupPage })
const connection = async () => ({
  Component: (await import('./ConnectionPage')).ConnectionPage,
})

/**
 * The catalogue, a setup and a connection are pages of their own, without the
 * header and tabs of the projects. Under a project the catalogue starts with it
 * as the destination; without one, the setup asks. The workspace address of a
 * connection, the one older links use, leads to it under its project.
 */
export default {
  workspace: [
    { path: 'sources/new', lazy: catalogue },
    { path: 'sources/new/:connector', lazy: setup },
    { path: 'sources/:connectionId', lazy: connection },
    { path: 'p/:project/sources/new', lazy: catalogue },
    { path: 'p/:project/sources/new/:connector', lazy: setup },
    { path: 'p/:project/sources/:connectionId', lazy: connection },
  ],
} satisfies FeatureRoutes
