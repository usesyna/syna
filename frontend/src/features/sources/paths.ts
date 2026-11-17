/** URL builders of the sources feature, next to `paths.sources` in '@/lib/paths'. */
export const sourcePaths = {
  catalogue: (workspace: string) => `/w/${workspace}/sources/new`,
  setup: (workspace: string, connector: string) => `/w/${workspace}/sources/new/${connector}`,
  connection: (workspace: string, connectionId: string, tab?: string) =>
    `/w/${workspace}/sources/${connectionId}${tab ? `?tab=${tab}` : ''}`,
  /** A connection being set up: the setup of its connector, resumed. */
  draft: (workspace: string, connector: string, connectionId: string) =>
    `/w/${workspace}/sources/new/${connector}?draft=${connectionId}`,
}
