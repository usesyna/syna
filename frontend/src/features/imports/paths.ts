/** URL builders of the imports feature. */
export const importPaths = {
  start: (workspace: string, project: string) => `/w/${workspace}/p/${project}/import`,
  run: (workspace: string, project: string, importId: string) =>
    `/w/${workspace}/p/${project}/import/${importId}`,
}
