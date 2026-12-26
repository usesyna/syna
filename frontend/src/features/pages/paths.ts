/** URL builders of the pages feature, next to the project ones in '@/lib/paths'. */
export const pagePaths = {
  page: (workspace: string, project: string, pageId: string) =>
    `/w/${workspace}/p/${project}/pages/${pageId}`,
  /** The map of the project's databases. */
  databases: (workspace: string, project: string) => `/w/${workspace}/p/${project}/databases`,
  trash: (workspace: string, project: string) => `/w/${workspace}/p/${project}/trash`,
}
