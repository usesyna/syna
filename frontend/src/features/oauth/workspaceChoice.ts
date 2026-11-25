/** The value of the workspace select that means every workspace of the person. */
export const ALL_WORKSPACES = 'all'

/**
 * The workspace an approval is limited to: null for every workspace only when the person
 * chose that, and undefined when the chosen one is no longer theirs, so that they choose
 * again rather than grant every workspace by accident.
 */
export function approvalWorkspace(
  chosen: string,
  workspaces: readonly { id: string }[],
): string | null | undefined {
  if (chosen === ALL_WORKSPACES) return null
  return workspaces.some((workspace) => workspace.id === chosen) ? chosen : undefined
}
