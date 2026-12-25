/** URL builders of the capture feature. The inbox belongs to the person, not to a workspace. */
export const capturePaths = {
  inbox: '/capture',
  /** The inbox with the filing dialog open on one capture. */
  file: (captureId: string) => `/capture?file=${encodeURIComponent(captureId)}`,
  /** The page the bookmarklet and the share target open. */
  new: '/capture/new',
  settings: '/settings/you/tokens?open=you.bookmarklet',
}
