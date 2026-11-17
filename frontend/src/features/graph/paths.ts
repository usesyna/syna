/** URL builders of the knowledge graph. The view lives in the address: a node, a project, a depth. */
export const graphPaths = {
  home: (workspace: string) => `/w/${workspace}/graph`,
  /** The graph centred on a node: `page:<id>`, `item:<id>`, `whiteboard:<id>`... */
  node: (workspace: string, nodeId: string) =>
    `/w/${workspace}/graph?node=${encodeURIComponent(nodeId)}`,
  /** The overview of one project. */
  project: (workspace: string, projectId: string) =>
    `/w/${workspace}/graph?project=${encodeURIComponent(projectId)}`,
}
