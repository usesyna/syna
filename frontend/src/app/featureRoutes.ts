import type { RouteObject } from 'react-router'

/**
 * The routes a feature contributes. Each feature folder exports one of these
 * as the default export of src/features/<feature>/routes.tsx; the router picks
 * it up on its own, so adding a feature never edits a shared file.
 */
export interface FeatureRoutes {
  /** Outside the app shell and open to anyone, such as /login. Absolute paths. */
  public?: RouteObject[]
  /** Inside the app shell for a signed-in person, not tied to a workspace, such as /account. */
  shell?: RouteObject[]
  /** Inside a workspace: paths relative to /w/:workspace (use `index: true` for its home). */
  workspace?: RouteObject[]
}
