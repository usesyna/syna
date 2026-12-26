/** Where a page shared with this person is read. */
export const sharedPath = (workspace: string, grantId: string, pageId?: string) =>
  `/w/${workspace}/shared/${grantId}${pageId ? `/${pageId}` : ''}`

/** A page by its id alone: its project is found on the way. */
export const pageLink = (pageId: string) => `/pages/${pageId}`
