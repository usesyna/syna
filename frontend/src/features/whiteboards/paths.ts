/** URL builders of the whiteboards feature, next to the project ones in '@/lib/paths'. */
export const whiteboardPaths = {
  board: (workspace: string, project: string, whiteboardId: string) =>
    `/w/${workspace}/p/${project}/whiteboards/${whiteboardId}`,
}

/** The whiteboard open in the URL, if any. */
export function whiteboardIdIn(pathname: string): string | null {
  return /\/whiteboards\/([^/]+)/.exec(pathname)?.[1] ?? null
}
