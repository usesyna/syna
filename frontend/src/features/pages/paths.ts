/** URL builders of the pages feature, next to the project ones in '@/lib/paths'. */
export const pagePaths = {
  page: (workspace: string, project: string, pageId: string) =>
    `/w/${workspace}/p/${project}/pages/${pageId}`,
  trash: (workspace: string, project: string) => `/w/${workspace}/p/${project}/trash`,
}
