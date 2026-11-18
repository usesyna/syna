/**
 * URL builders of the sources feature. A source belongs to the project it imports
 * into, so its addresses live under that project (`p/<project>/sources`); without a
 * project they are those of "All projects" (`sources`), where the catalogue asks
 * for the project and an old link to a connection finds its project.
 */
const list = (workspace: string, project?: string) =>
  project ? `/w/${workspace}/p/${project}/sources` : `/w/${workspace}/sources`

export const sourcePaths = {
  /** The Sources tab of a project, or of "All projects". */
  list,
  /** The catalogue; from a project, that project is the destination already chosen. */
  catalogue: (workspace: string, project?: string) => `${list(workspace, project)}/new`,
  setup: (workspace: string, connector: string, project?: string) =>
    `${list(workspace, project)}/new/${connector}`,
  connection: (workspace: string, connectionId: string, project?: string, tab?: string) =>
    `${list(workspace, project)}/${connectionId}${tab ? `?tab=${tab}` : ''}`,
  /** A connection being set up: the setup of its connector, resumed. */
  draft: (workspace: string, connector: string, connectionId: string, project?: string) =>
    `${list(workspace, project)}/new/${connector}?draft=${connectionId}`,
}
