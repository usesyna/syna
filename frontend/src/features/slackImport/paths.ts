/** URL builders of the import of Slack. */
export const slackPaths = {
  start: (workspace: string) => `/w/${workspace}/slack-import`,
  run: (workspace: string, importId: string) => `/w/${workspace}/slack-import/${importId}`,
}
